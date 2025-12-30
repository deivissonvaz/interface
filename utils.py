# seu_projeto/utils.py
import json
import pandas as pd
import re
import os
import difflib
import shutil
from pathlib import Path
import unicodedata
import uuid
from datetime import datetime
import pytz
import time
from typing import Optional, Set, Union, Any, Dict, List
from PIL import Image
import fitz  # PyMuPDF
from typing import Optional, Dict
from collections import defaultdict
from functools import partial
import queue
from queue import Queue
from flask import session, has_request_context, request, has_app_context, render_template
import config
from config import ProjectPaths, PROJECTS_ROOT_DIR, GLOBAL_CONFIG_FILE, BASE_DIR
import logging
from flask_login import current_user
from modelos.log import LogEntry
from werkzeug.datastructures import FileStorage
import zipfile
import io
from openpyxl import Workbook
from openpyxl.utils.dataframe import dataframe_to_rows
from pypdf import PdfReader
from pypdf.errors import PdfReadError

BRASILIA_TZ = pytz.timezone('America/Sao_Paulo')

IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.bmp']

# Usamos o logger padrão do Python para registrar falhas no log de auditoria
logger = logging.getLogger(__name__)
# -------------------- Configuração do Tesseract OCR --------------------
try:
    import pytesseract

    HAVE_TESSERACT = True
    # ATENÇÃO: Você pode remover ou externalizar este caminho
    pytesseract.pytesseract.tesseract_cmd = r"C:\Users\deivisson.souza\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"
except Exception:
    HAVE_TESSERACT = False

# Regex utilitário (OK ser global)
regex_tolerante = re.compile(
    r"((?:\d{3}[.\s\u00A0-]?){4}\d{3}|\d{15})",
    flags=re.UNICODE
)


class SQLAlchemyHandler(logging.Handler):
    """
    Redireciona logs do Python para a tabela LogEntry, mas apenas
    se houver um contexto de aplicação ativo.
    """

    def emit(self, record):
        # ---------------------------------------------------------
        # 1. PROTEÇÃO CRÍTICA:
        # ... (mantém a lógica existente)
        # ---------------------------------------------------------
        if not has_app_context():
            return

        # Ajuste o import conforme sua estrutura, mantendo-o dentro do try/catch para segurança
        from modelos.log import LogEntry
        from extensions import db

        # === CORREÇÃO DE FUSO HORÁRIO ===
        # 2. Gerar o timestamp no fuso de Brasília (BRT)
        # Usa a constante BRASILIA_TZ definida no topo do módulo.
        try:
            timestamp = datetime.now(BRASILIA_TZ)
        except NameError:
            # Fallback seguro para evitar que a inicialização trave, usando UTC.
            timestamp = datetime.utcnow()
            # Não registrar erro aqui para evitar recursão infinita no handler
        # ================================

        # Pega a mensagem do log
        log_message = self.format(record)

        # Tenta pegar dados do contexto da requisição (se houver)
        user_id = None
        ip = None
        resource = record.filename

        # Verifica contexto de REQUISIÇÃO (HTTP) para pegar IP e Usuário
        if has_request_context():
            ip = request.remote_addr
            # Proteção extra ao acessar current_user
            try:
                if hasattr(current_user, 'is_authenticated') and current_user.is_authenticated:
                    user_id = current_user.id
            except Exception:
                pass

            if record.levelno >= logging.ERROR:
                resource = f"{request.method} {request.path}"

        details = log_message
        if record.exc_info:
            details += f"\nTraceback: {self.format(record)}"

        try:
            LogEntry.add_log(
                # === ARGUMENTO ADICIONADO PARA RESOLVER O TypeError ===
                timestamp=timestamp,
                # ====================================================
                action=record.msg[:128] if isinstance(record.msg, str) else "Log System",
                level=record.levelname,
                user_id=user_id,
                resource=resource,
                details=details,
                ip_address=ip
            )
        except Exception:
            # Se falhar o DB, usa o tratador de erro padrão do logging
            self.handleError(record)

# -------------------- Funções Utilitárias (Estadeless) --------------------

def clean_digits(candidate: Optional[str]) -> str:
    """Remove todos os caracteres não-dígitos de uma string."""
    return re.sub(r"\D", "", (candidate or ""))


def normalize_text(s: Optional[str]) -> str:
    """Limpa e normaliza o texto: substitui espaços estranhos e consolida múltiplos espaços."""
    if not s:
        return ""
    s = s.replace("\u00A0", " ").replace("\u200B", "").replace("\u2009", " ").replace("\r", " ")
    return re.sub(r"\s+", " ", s).strip()


def pixmap_to_pil(pix: fitz.Pixmap) -> Image.Image:
    """Converte um objeto Pixmap do PyMuPDF para um objeto Image do Pillow."""
    mode = "RGB" if pix.n in (3, 4) else "L"
    img = Image.frombytes(mode, [pix.width, pix.height], pix.samples)
    if pix.n == 4:
        img = img.convert("RGB")
    return img


def similar_autorizacao(num_detectado: str, lista_ref: Set[str], cutoff: float = 0.8) -> Optional[str]:
    """
    Tenta encontrar um match aproximado na lista de referência,
    dando mais peso (60%) à coincidência dos últimos 6 dígitos.
    """
    if not num_detectado or len(clean_digits(num_detectado)) < 6:
        return None

    num_detectado = clean_digits(num_detectado)
    ultimos6 = num_detectado[-6:]
    melhor_match, melhor_score = None, 0.0

    for ref in lista_ref:
        ref_clean = clean_digits(ref)
        if len(ref_clean) < 6:
            continue

        # Distância de Levenshtein (similaridade global)
        global_score = difflib.SequenceMatcher(None, num_detectado, ref_clean).ratio()
        # Similaridade nos últimos 6 dígitos (mais importante)
        tail_score = difflib.SequenceMatcher(None, ultimos6, ref_clean[-6:]).ratio()

        # Score ponderado: 40% Global, 60% Últimos 6 dígitos
        score = 0.4 * global_score + 0.6 * tail_score

        if score > melhor_score:
            melhor_score, melhor_match = score, ref_clean

    return melhor_match if melhor_score >= cutoff else None


# Fila de Progresso: Usada para comunicação entre a thread de trabalho e a rota SSE
PROGRESS_QUEUES = defaultdict(Queue)


def progress_callback_to_queue(curr, total, project_id=None):
    """Função de callback para enviar o progresso à fila do projeto específico."""
    if project_id:
        PROGRESS_QUEUES[project_id].put(f"{curr}/{total}")


# --- Funções Utilitárias Locais ---

def get_project_paths(project_id: str) -> ProjectPaths:
    """Retorna o objeto ProjectPaths para um ID de projeto e garante que os dirs existam."""
    paths = ProjectPaths(project_id)
    paths.create_dirs()  # Garante que exista, caso tenha sido apagado
    return paths


def get_paths() -> Optional[Dict]:
    """Retorna os caminhos do projeto ativo ou None se não houver projeto."""
    project_id = session.get('project_id')
    if not project_id:
        return None
    # Assume que get_project_paths retorna um dicionário de caminhos ou ProjectPaths.
    # O código fornecido usa como dicionário, então ajustei a tipagem para Dict para consistência.
    # Se get_project_paths retornar o objeto ProjectPaths, o código nos blocos precisa de ajustes (ex: paths.pdfs_input em vez de paths['pdfs_input']).
    return get_project_path(project_id)


def slugify(value: str) -> str:
    """
    Cria um slug seguro para diretórios a partir de uma string.
    Ex: 'Meu Projeto 1!' -> 'meu-projeto-1'
    """
    value = str(value)
    # 1. Remove acentos e caracteres não-ASCII

    value = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode('ascii')
    # 2. Remove caracteres que não são letras, números ou hífens/espaços
    value = re.sub(r'[^\w\s-]', '', value).strip().lower()
    # 3. Substitui múltiplos espaços/hífens por um único hífen
    return re.sub(r'[-\s]+', '-', value)


def create_new_project(nup_sei: str, razao_social: str, cnpj: str, project_name: str = None) -> str:
    """
    Gera o ID do projeto, cria a estrutura de pastas e salva o metadata.json.
    """
    # --- 1. Geração do ID do Projeto ---
    try:
        nup_slug = slugify(nup_sei)
        cnpj_slug = slugify(cnpj)
        # O ID é a combinação, garante unicidade com uuid
        project_id_name = f"{nup_slug}_{cnpj_slug}_{str(uuid.uuid4())[:8]}"
        project_id = project_id_name
        user_creater = get_safe_user_id()
    except Exception as e:
        raise ValueError(f"Erro na geração do ID do projeto. Verifique as entradas: {e}")

    # --- 2. Definição da Estrutura e CRIAÇÃO das Pastas ---

    # Usa pathlib.Path para construir o caminho completo
    # 🚨 GARANTIR que PROJECTS_ROOT_DIR seja um objeto Path (ou Path(str) antes de usar /)
    project_full_path = PROJECTS_ROOT_DIR / project_id_name

    # 2a. Criação de pastas com ProjectPaths
    try:
        # Se ProjectPaths espera APENAS o ID do projeto, assumimos que ela
        # sabe o caminho base PROJECTS_ROOT_DIR internamente.
        paths = ProjectPaths(project_id)

        # O método create_dirs() deve ser robusto (Path.mkdir(parents=True, exist_ok=False))
        paths.create_dirs()

    except FileExistsError:
        # Isso significa que, por coincidência, o ID gerado já existe (improvável com UUID)
        raise Exception(f"Pasta do projeto já existe: {project_id_name}")

    except Exception as e:
        # Pega erros de permissão, disco cheio, I/O, etc.
        raise Exception(f"Falha ao criar a estrutura de pastas em '{project_full_path.parent}'. Erro: {e}")

    # --- 3. Dados e Salvamento de Metadados ---
    metadata = {
        'project_name': project_name or project_id_name,
        'status': 'Criado, aguardando importação de PDF',
        'criado_em': datetime.now().isoformat(),
        'cnpj': cnpj,
        'razao_social': razao_social,
        'nup_sei': nup_sei,
        'usuario_criador': user_creater,
        'ultimo_usuario_alterador': user_creater
    }

    metadata_path = project_full_path / 'metadata.json'  # Usa Path aqui

    try:
        # Salva o metadata.json
        # Abre o arquivo usando o objeto Path
        with metadata_path.open('w', encoding='utf-8') as f:
            json.dump(metadata, f, indent=4, ensure_ascii=False)

    except Exception as e:
        # Se a escrita falhar, tente limpar a pasta criada.
        # import shutil
        # shutil.rmtree(project_full_path, ignore_errors=True)
        raise Exception(f"Falha ao salvar metadados para {project_name}. Erro: {e}")

    # --- 4. Retorno ---
    return project_id

def _remover_com_forca(func, path, exc_info):
    # Verifica se é um erro de permissão
    if not os.access(path, os.W_OK):
        # Tenta forçar a permissão de escrita
        os.chmod(path, os.stat.S_IWUSR)
        try:
            # Tenta executar a função original (func) novamente
            func(path)
        except Exception:
            # Se falhar, relança o erro
            raise
    else:
        # Se não for permissão, ou for outro erro, relança
        raise

def delete_project(project_id: str) -> None:
    """
    Remove completamente o diretório de um projeto, verificando e limpando
    os subdiretórios antes de tentar a exclusão da raiz.
    """
    paths = get_project_paths(project_id)
    project_dir = paths.project_root

    # 1. Lista de diretórios a serem deletados, do mais profundo para o mais raso.
    # Excluímos a raiz ('project_dir') desta lista para deletá-la por último.
    # Note que 'paths.all_dirs' deve estar definido do mais raso para o mais fundo
    # para que esta lógica de exclusão funcione corretamente.

    # Se 'paths.all_dirs' lista tudo, excluímos a raiz para deletá-la por último.
    # Os subdiretórios devem ser deletados usando rmtree() se tiverem conteúdo.
    sub_dirs = [d for d in paths.all_dirs if d != project_dir]

    # Tentativa de exclusão dos subdiretórios (do mais fundo ao mais raso, se possível)
    for dir_path in reversed(sub_dirs):
        try:
            if dir_path.exists():
                print(f"Tentando remover subdiretório: {dir_path}")
                # Usamos rmtree() em subdiretórios que podem conter arquivos (como output/images)
                # O 'onerror' é aplicado aqui, onde os erros de permissão ocorrem.
                shutil.rmtree(dir_path, onerror=_remover_com_forca)
        except Exception as e:
            # Captura a falha na exclusão, mas continua para o próximo diretório
            print(f"Falha ao deletar subdiretório {dir_path}: {e}. Tentando continuar...")
            # Não relança o erro, permitindo que a exclusão continue.

    # 2. Exclusão do diretório raiz (só deve conter pastas vazias agora)
    try:
        if project_dir.exists():
            print(f"Tentando remover diretório raiz: {project_dir}")
            # Tenta a exclusão da raiz. Se a pasta raiz estiver vazia, deve funcionar.
            # Se a exclusão dos subdiretórios acima falhou, a raiz também falhará.
            shutil.rmtree(project_dir, onerror=_remover_com_forca)

        # 3. Limpeza de sessão
        from flask import session
        if session.get('project_id') == project_id:
            session.pop('project_id', None)

    except Exception as e:
        # Captura o erro final de exclusão da raiz
        print(f"Erro CRÍTICO ao excluir o projeto {project_id} (raiz): {e}")

def get_current_project_id(create_if_none: bool = True) -> Optional[str]:
    """
    Obtém o ID do projeto da sessão do usuário.
    Se não existir, cria um novo (a menos que create_if_none=False).
    """
    if 'project_id' not in session or not (PROJECTS_ROOT_DIR / session['project_id']).exists():
        if create_if_none:
            session['project_id'] = create_new_project()
        else:
            return None
    return session['project_id']


def get_base_autorizacao_data(nu_autorizacao):
    """
    Função auxiliar para obter os dados fixos necessários:
    "Data" (de "Data/Hora"), "Valor Total da Autorização", e "Num. Autorização".
    Reaproveita a lógica da rota existente.
    """
    # ... (Reaproveitar a lógica do caminho do CSV 'dados_autorizacoes_detalhados.csv')
    project_id = get_current_projeto_id(create_if_none=False)
    paths = get_project_path(project_id)
    input_csv_path = paths.images_dir / "dados_autorizacoes_detalhados.csv"  # Usando o mesmo nome da rota original

    if not input_csv_path.exists():
        return None  # Indica que o arquivo principal não existe

    try:
        all_cols = ["Num. Autorização", "Data/Hora", "Valor Pago pelo MS"]
        df = pd.read_csv(input_csv_path, usecols=all_cols)
    except Exception:
        return None

    # Filtrar e processar
    df_auth = df[df["Num. Autorização"] == nu_autorizacao].copy()

    if df_auth.empty:
        return None

    # Processamento de Data/Hora e Valor Total
    df_auth["Data"] = pd.to_datetime(df_auth["Data/Hora"], errors='coerce', dayfirst=True).dt.strftime('%d/%m/%Y')

    # Coluna base para o valor total
    valor_total = df_auth["Valor Pago pelo MS"].sum()

    # Montar o dicionário de dados base
    dados_base = {
        'Num. Autorização': nu_autorizacao,
        'Data': df_auth.iloc[0]['Data'],
        'Valor Total da Autorização': valor_total
    }

    return dados_base


def get_ocorrencias_csv_path():
    """Retorna o caminho completo para o CSV de ocorrências."""
    project_id = get_current_projeto_id(create_if_none=False)
    paths = get_project_path(project_id)
    return paths.output_dir / "autorizacoes_ocorrencias.csv"


def get_authorizations_with_occurrences():
    """
    Retorna um dicionário com o número de ocorrências para cada autorização.
    Estrutura: {num_autorizacao: número_ocorrências}
    As chaves são inteiros para compatibilidade com os dicts de autorizações.
    """
    ocorrencias_csv_path = get_ocorrencias_csv_path()
    
    if not ocorrencias_csv_path.exists():
        return {}
    
    try:
        import pandas as pd
        df_ocorrencias = pd.read_csv(ocorrencias_csv_path)
        
        # Cria um dicionário contando as ocorrências para cada autorização
        result = {}
        for auth_num in df_ocorrencias['Num. Autorização'].unique():
            # Remove pontos para normalizar: 998.469.561.934.495 -> 998469561934495
            # Depois converte para int para compatibilidade com as chaves dos dicts
            auth_num_normalizado = int(str(auth_num).replace('.', ''))
            
            ocorrencias_str = df_ocorrencias[df_ocorrencias['Num. Autorização'] == auth_num]['Ocorrências'].iloc[0]
            
            # Conta as ocorrências separadas por " ; "
            if isinstance(ocorrencias_str, str) and ocorrencias_str.strip():
                count = len([o for o in ocorrencias_str.split(' ; ') if o.strip()])
            else:
                count = 0
            
            result[auth_num_normalizado] = count
        
        return result
    except Exception:
        return {}


def set_project_name(project_id: str, name: str):
    """
    Armazena o nome de exibição do projeto, associando-o ao seu ID.
    (Isto é um placeholder. A implementação real depende de onde
     você armazena os metadados do projeto - ex: banco de dados, arquivo JSON.)
    """
    # Exemplo: Salvar em um arquivo de metadados simples
    metadata_path = PROJECTS_ROOT_DIR / project_id / "metadata.json"

    # Criar um novo metadado ou atualizar um existente
    import json
    data = {'name': name}

    with open(metadata_path, 'w') as f:
        json.dump(data, f)

    # Você também pode querer atualizar um banco de dados aqui.
    return True


def get_project_details(project_name: str):
    """
    Busca os detalhes de um projeto específico dentro da pasta 'projects',
    utilizando a estrutura ProjectPaths definida no config.
    """

    # 1. Utiliza a função do config para obter o objeto de caminhos
    project_paths = get_project_path(project_name)

    # Verifica se o diretório do projeto existe
    if not project_paths.project_root.is_dir():
        return None

    details = {
        'name': project_name,
        # Converte o objeto Path de volta para string se necessário, ou use diretamente o Path
        'path': str(project_paths.project_root),
        'status': 'Projeto não inicializado',  # Status padrão inicial
    }

    # O arquivo de metadados agora é definido no ProjectPaths
    metadata_file = project_paths.project_metadata_filename

    if metadata_file.exists():
        try:
            with open(metadata_file, 'r', encoding='utf-8') as f:
                project_data = json.load(f)

                # Coleta as informações do arquivo de metadados
                details['status'] = project_data.get('status', 'Concluído')
                details['project_name'] = project_data.get('project_name', project_name)
                details['cnpj'] = project_data.get('cnpj', 'N/A')
                details['razao_social'] = project_data.get('razao_social', 'N/A')
                details['nup_sei'] = project_data.get('nup_sei', 'N/A')
                details['criado_em'] = project_data.get('criado_em', 'N/A')
                # Adicione qualquer outro dado que você armazena aqui (ex: contagem de imagens)

        except json.JSONDecodeError:
            details['status'] = 'Erro: Arquivo JSON de metadados inválido'
        except Exception as e:
            details['status'] = f'Erro de Leitura: {e}'

    return details


# --- Funções de Persistência de Configuração Global ---

def load_config() -> dict:
    """Carrega as configurações globais da aplicação (do disco, se existirem)."""
    if GLOBAL_CONFIG_FILE.exists():
        with open(GLOBAL_CONFIG_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)

    # Configuração padrão (sem lógica de modelo, focado no ambiente)
    return {
        "global_status": "OK",
        "default_model_name": "YOLOv5 v1 (Placeholder)"
    }


def salvar_config(config_data: dict):
    """Salva as configurações globais da aplicação no disco."""
    with open(GLOBAL_CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config_data, f, indent=4)


def get_current_projeto_id(create_if_none: bool = False) -> Optional[str]:
    """Retorna o ID do projeto ativo na sessão, opcionalmente criando um novo."""
    project_id = session.get('project_id')

    if not project_id and create_if_none:
        project_id = create_new_project()

    return project_id


def get_project_path(project_id: str) -> ProjectPaths:
    """Retorna o objeto ProjectPaths para um ID de projeto dado."""
    return ProjectPaths(project_id)

def is_valid_cnpj(cnpj: str) -> bool:
    """
    Valida um CNPJ usando o algoritmo de dígitos verificadores.
    
    Args:
        cnpj: CNPJ como string (pode conter pontos, barras, etc.)
    
    Returns:
        True se é um CNPJ válido, False caso contrário
    """
    # Remove caracteres não-dígitos
    cnpj = re.sub(r'\D', '', str(cnpj))
    
    # Verifica se tem exatamente 14 dígitos
    if len(cnpj) != 14 or not cnpj.isdigit():
        return False
    
    # Rejeita CNPJs com todos os dígitos iguais (00000000000000, 11111111111111, etc.)
    if len(set(cnpj)) == 1:
        return False
    
    # Calcula o primeiro dígito verificador
    sequencia = '5432987654321'
    soma = sum(int(cnpj[i]) * int(sequencia[i]) for i in range(12))
    resto = soma % 11
    dv1 = 0 if resto < 2 else 11 - resto
    
    # Calcula o segundo dígito verificador
    sequencia = '6543298765432'
    soma = sum(int(cnpj[i]) * int(sequencia[i]) for i in range(12)) + dv1 * 2
    resto = soma % 11
    dv2 = 0 if resto < 2 else 11 - resto
    
    # Verifica se os dígitos verificadores batem
    return int(cnpj[12]) == dv1 and int(cnpj[13]) == dv2

def load_metadata(metadata_path: Union[str, Path]) -> dict:
    """
    Carrega e retorna o conteúdo do arquivo metadata.json.

    Aceita o caminho como string ou como objeto Path.
    """

    # 1. CONVERSÃO: Garante que o caminho é um objeto Path
    if isinstance(metadata_path, str):
        metadata_path = Path(metadata_path)

    # 2. Verifica a existência e carrega
    if metadata_path.exists():
        try:
            # metadata_path é garantidamente um objeto Path aqui
            with open(metadata_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except json.JSONDecodeError:
            print(f"Erro ao decodificar JSON em: {metadata_path}")
            return {}
        except FileNotFoundError:
            # Embora .exists() já tenha checado, é uma boa prática
            print(f"Arquivo não encontrado (Erro de permissão?): {metadata_path}")
            return {}

    # Retorna dicionário vazio se o arquivo não existir
    return {}


def log_action(action, resource=None, details=None):
    """
    Função que registra uma ação de auditoria no banco de dados,
    utilizando o fuso horário de Brasília (BRT/UTC-3) para o timestamp.
    Em caso de falha, registra o erro no log de arquivo.
    """

    # 1. Gera o timestamp com o fuso horário correto (Brasília/BRT)
    # Isso resolve o problema das 3 horas.
    timestamp = datetime.now(BRASILIA_TZ)

    # 2. Tenta obter o ID do usuário (Lógica simplificada)
    user_id = 0  # ID padrão para usuários não identificados (Sistema/Anônimo)
    try:
        if current_user and current_user.is_authenticated:
            user_id = current_user.id
    except RuntimeError:
        # Chamada fora de um contexto de requisição Flask (Ex: Worker, Testes)
        pass
    except AttributeError:
        # current_user não definido
        pass

    # 3. Registra no DB (LogEntry)
    try:
        # ⚠️ NOTA CRÍTICA: O método LogEntry.add_log DEVE ser atualizado
        # para aceitar e salvar o argumento 'timestamp'.
        LogEntry.add_log(
            timestamp=timestamp,  # NOVO ARGUMENTO TIMEZONE-AWARE
            user_id=user_id,
            action=action,
            resource=resource,
            details=details
        )
    except NameError:
        # Caso LogEntry não esteja definido/importado
        logger.error(f"FALHA CRÍTICA AO SALVAR LOG DE AUDITORIA: Classe 'LogEntry' não encontrada. Ação='{action}'")
    except Exception as e:
        # Se falhar ao salvar no DB, registra o erro no log de arquivo (app.logger)
        timestamp_str = timestamp.strftime("%Y-%m-%d %H:%M:%S (%Z)")
        logger.error(f"FALHA AO SALVAR LOG DE AUDITORIA: Timestamp='{timestamp_str}', Ação='{action}', Erro: {e}")

        # Opcional: Se estiver usando SQLAlchemy e precisar de rollback em caso de falha de DB
        # from extensions import db
        # try:
        #     db.session.rollback()
        # except Exception:
        #     pass

# Função auxiliar para obter o ID do usuário de forma segura
def get_safe_user_id():
    """Retorna o ID do usuário logado ou 'UNKNOWN_USER' se não puder ser obtido."""
    # Usamos getattr para obter 'id' de current_user, com um fallback de string 'UNKNOWN_USER'
    # Depois, convertemos para string para usar em logs e f-strings.
    try:
        if current_user and current_user.is_authenticated:
            return str(current_user.id)
    except Exception:
        # Se ocorrer um erro (ex: fora do contexto da aplicação), retorna UNKNOWN
        pass
    return 'UNKNOWN_USER'


def get_project_content_summary(paths: ProjectPaths) -> Dict[str, Any]:
    """
    Varre o projeto para coletar arquivos na raiz, input e output,
    utilizando a estrutura de caminhos definida em ProjectPaths.

    Args:
        paths: Uma instância de ProjectPaths para o projeto ativo.

    Returns:
        Um dicionário com listas de caminhos relativos e contagem.
    """
    project_root = paths.project_root
    summary: Dict[str, Any] = {
        'root_files': [],
        'metadata_file_found': False,  # Nova chave para status do metadado
        'input_files_general': [],
        'input_images': [],
        'output_images': [],
        'output_files_general': [],
        'total_files': 0
    }

    if not project_root.exists():
        return summary

    # Caminho relativo do arquivo de metadados para comparação (ex: 'metadata.json')
    metadata_relative_path = str(paths.project_metadata_filename.relative_to(project_root))

    # Percorre o diretório do projeto recursivamente
    for item in project_root.rglob('*'):
        if item.is_file():
            summary['total_files'] += 1
            relative_path = str(item.relative_to(project_root))
            file_suffix = item.suffix.lower()
            is_image = file_suffix in IMAGE_EXTENSIONS

            # 1. Arquivo de Metadados (Tratamento especial)
            if relative_path == metadata_relative_path:
                summary['metadata_file_found'] = True
                continue  # Não o adicionamos a 'root_files' para evitar duplicidade, mas ele é um arquivo raiz

            # 2. Outros Arquivos na Raiz
            if item.parent == project_root:
                summary['root_files'].append(relative_path)

            # 3. Arquivos de Imagens/Resultados no Diretório Específico de Output
            elif item.is_relative_to(paths.images_dir) and is_image:
                summary['output_images'].append(relative_path)

            # 4. Outros Arquivos no Output
            elif item.is_relative_to(paths.output_dir):
                summary['output_files_general'].append(relative_path)

            # 5. Arquivos de Input
            elif item.is_relative_to(paths.input_dir):
                if is_image:
                    summary['input_images'].append(relative_path)
                else:
                    summary['input_files_general'].append(relative_path)

    print(
        f"Sumário do Projeto: Metadados encontrado: {summary['metadata_file_found']}. Output Imagens: {len(summary['output_images'])}")

    return summary


def get_project_name_from_zip(file: FileStorage) -> str | None:
    """
    Tenta encontrar o nome do projeto dentro do arquivo project_metadata.json na RAIZ do ZIP.

    Args:
        file: Objeto FileStorage (o arquivo ZIP enviado).

    Returns:
        O nome do projeto (string) ou None em caso de falha.
    """
    # Volta o ponteiro do arquivo para o início
    file.seek(0)

    try:
        with zipfile.ZipFile(file, 'r') as zip_ref:
            # Caminho esperado do arquivo de metadados DENTRO DA RAIZ DO ZIP
            metadata_file_name = "project_metadata.json"  # <-- CORREÇÃO AQUI

            # Busca direta pelo nome do arquivo
            if metadata_file_name in zip_ref.namelist():
                # Lê o conteúdo do arquivo
                with zip_ref.open(metadata_file_name) as json_file:
                    data = json.load(json_file)

                    # Retorna o nome do projeto (ajuste a chave se necessário)
                    return data.get("project_name")
            else:
                logger.warning(f"Arquivo '{metadata_file_name}' não encontrado na RAIZ do ZIP.")
                return None

    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, Exception) as e:
        logger.error(f"Falha ao ler metadados do ZIP: {e}", exc_info=True)
        return None
    finally:
        # Volta o ponteiro do arquivo ao início, preparando para a extração total
        file.seek(0)


def resolve_project_metadata_from_disk(paths: ProjectPaths, temp_project_name: str) -> Dict[str, Any]:
    """
    Lê o arquivo de metadados do projeto já extraído no disco e retorna todos os campos.
    Procura na raiz e no primeiro subdiretório.

    Args:
        paths: Objeto ProjectPaths para o projeto.
        temp_project_name: Nome de fallback caso o nome não seja encontrado no metadado.

    Returns:
        Um dicionário contendo 'project_name', 'razao_social', 'cnpj' e 'nup_sei'.
    """

    # 1. Tentativas de Caminho
    # Caminho 1: Direto na raiz do projeto temporário (Ex: /temp_id/metadata.json)
    search_paths = [paths.project_metadata_filename]

    # Caminho 2: Procura no primeiro subdiretório (Ex: /temp_id/pasta_projeto/metadata.json)
    try:
        # Pega a raiz do projeto temporário (onde o ZIP foi extraído)
        root_dir = paths.project_root

        # Lista os itens na raiz e filtra o primeiro diretório
        for item in os.listdir(root_dir):
            potential_subdir = os.path.join(root_dir, item)

            if os.path.isdir(potential_subdir):
                # Assume que a raiz real do projeto está neste subdiretório
                subdir_metadata_path = os.path.join(potential_subdir, "metadata.json")
                search_paths.append(Path(subdir_metadata_path))
                # Paramos no primeiro subdiretório encontrado
                break
    except Exception as e:
        logger.debug(f"Erro ao procurar subdiretório para metadados: {e}")
        pass

    # Metadados de fallback
    metadata = {
        'project_name': temp_project_name,
        'razao_social': None,
        'cnpj': None,
        'nup_sei': None  # Adicionando nup_sei ao fallback para clareza
    }

    # 2. Leitura
    for path in search_paths:
        if path.exists():
            logger.info(f"Metadata file found at: {path}")
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                # Atualiza os metadados com os valores lidos
                metadata['project_name'] = data.get("project_name") or temp_project_name
                metadata['razao_social'] = data.get("razao_social")
                metadata['cnpj'] = data.get("cnpj")
                metadata['nup_sei'] = data.get("nup_sei")

                logger.info(
                    f"Metadados lidos do disco com sucesso. CNPJ: {metadata['cnpj']}, NUP SEI: {metadata['nup_sei']}")
                return metadata  # Retorna assim que a leitura for bem-sucedida

            except json.JSONDecodeError:
                logger.error(
                    f"ERRO: Arquivo metadata.json encontrado em {path}, mas inválido (JSON mal formatado). Ignorando esta tentativa.")
                # Continua o loop para tentar o próximo caminho, se houver
                continue
            except Exception as e:
                logger.error(f"Erro desconhecido ao ler {path}: {e}", exc_info=True)
                # Continua o loop para tentar o próximo caminho, se houver
                continue

    def carregar_dados_autorizacoes(caminho_csv):
        df = pd.read_csv(caminho_csv, sep=';', encoding='utf-8')
        return df.to_dict('records')  # Retorna uma lista de dicionários para facilitar o uso no template/gerador

    # 3. Falha
    logger.error("Metadata file not found or could not be parsed in any location.")
    # Retorna o dicionário de fallback (com CNPJ/NUP SEI como None, o que causará o raise Exception na rota)
    return metadata


def update_project_metadata(project_path: str, current_user: str, action: str, **kwargs: Any):
    """
    Lê, atualiza e reescreve o arquivo metadata.json de um projeto
    com informações sobre a última alteração, o usuário e campos adicionais (ex: status).

    Args:
        project_path (str): O caminho absoluto para a pasta do projeto.
        current_user (str): O identificador (login/nome) do usuário que fez a alteração.
        action (str): Uma descrição breve da alteração realizada.
        **kwargs: Campos adicionais para atualizar no metadata.json (ex: status='Novo Status').
    """

    metadata_file = os.path.join(project_path, 'metadata.json')

    # 1. Carrega o conteúdo existente
    metadata: Dict[str, Any] = {}
    if os.path.exists(metadata_file):
        try:
            with open(metadata_file, 'r', encoding='utf-8') as f:
                metadata = json.load(f)
        except json.JSONDecodeError as e:
            # Substituindo print por logger para registro adequado
            logger.warning(f"AVISO: Arquivo {metadata_file} corrompido ou vazio. Iniciando novo. Detalhe: {e}")
            metadata = {}

    # 2. Define e aplica as informações da alteração e campos adicionais
    now_str = datetime.now().isoformat()

    # Adiciona **kwargs (incluindo 'status') ao dicionário de metadados antes da auditoria.
    # Isso garante que a auditoria e o histórico vejam o novo status.
    metadata.update(kwargs)

    # Campos de Auditoria
    metadata['last_modified_by'] = current_user
    metadata['last_modified_at'] = now_str

    # Campo 'action' para registro rápido
    metadata['action'] = action

    # 3. Gerencia o Histórico de Alterações
    if 'history' not in metadata:
        metadata['history'] = []

    metadata['history'].append({
        'user': current_user,
        'timestamp': now_str,
        'action': action,
        # Inclui o status atual (se existir) no histórico para rastreamento
        'status_snapshot': metadata.get('status')
    })

    # 4. Salva o arquivo de volta
    try:
        with open(metadata_file, 'w', encoding='utf-8') as f:
            json.dump(metadata, f, indent=4, ensure_ascii=False)

        # Log de sucesso
        logger.info(
            f"metadata.json atualizado com sucesso em {metadata_file}. Campos atualizados: {list(kwargs.keys())}")

    except Exception as e:
        # Lança a exceção (raise) para que o chamador (o bloco 'finally' da rota) possa tratá-la.
        # Isso garante que a falha de gravação de metadados não passe despercebida.
        logger.error(f"ERRO CRÍTICO: Não foi possível salvar metadata.json no caminho {metadata_file}. Detalhe: {e}",
                     exc_info=True)
        raise  # Propaga o erro


def update_project_id_and_metadata(old_project_id, new_project_id, project_name, razao_social, cnpj, nup_sei):
    """
    Atualiza o registro do projeto no Banco de Dados com o ID e metadados finais.
    Adiciona 'nup_sei' para evitar o erro de argumento inesperado.
    """
    # Sua lógica ORM (SQLAlchemy, Peewee, etc.) deve ser implementada aqui.

    # Exemplo (Recomendado):
    # session.query(Project).filter_by(id=old_project_id).update({
    #     'id': new_project_id,
    #     'name': project_name,
    #     'razao_social': razao_social,
    #     'cnpj': cnpj,
    #     'nup_sei': nup_sei  # <--- Inclua este campo na sua atualização do DB
    # })
    # session.commit()

    logger.info(f"DB atualizado de ID {old_project_id} para {new_project_id}. Nome: {project_name}. NUP SEI: {nup_sei}")


def rename_project_directory(old_project_id, new_project_id):
    """Renomeia o diretório físico do projeto no disco."""
    old_path = get_project_paths(old_project_id).project_root
    new_path = get_project_paths(new_project_id).project_root

    # É crucial garantir que o novo caminho não exista antes de renomear
    if os.path.exists(new_path):
        raise FileExistsError(f"O caminho de destino já existe: {new_path}")

    os.rename(old_path, new_path)
    logger.info(f"Diretório renomeado de {old_project_id} para {new_project_id}")


def rename_or_replace_project_directory(old_project_id: str, new_project_id: str):
    """
    Move o diretório do projeto 'old_project_id' para 'new_project_id'.
    O diretório de destino 'new_project_id' é excluído se já existir (sobrescrita).
    """
    paths_old = get_project_paths(old_project_id)
    paths_new = get_project_paths(new_project_id)

    old_path = paths_old.project_root  # Caminho do diretório temporário
    new_path = paths_new.project_root  # Caminho do diretório final

    # 1. Exclui o diretório de destino se ele existir (AÇÃO DE SOBRESCRITA)
    if os.path.exists(new_path):
        logger.warning(f"Sobrescrevendo diretório de projeto existente: {new_path}")
        shutil.rmtree(new_path)

    # 2. Move o diretório temporário para o destino.
    # Isso é seguro porque o destino foi limpo (ou nunca existiu).
    shutil.move(old_path, new_path)
    logger.info(f"Diretório temporário {old_project_id} movido para ID final {new_project_id}")

    # Após o shutil.move, o diretório temporário não existe mais no disco.

def carregar_dados_autorizacoes():
    # O encoding pode variar (latin1, cp1252, etc.) dependendo de como o CSV foi salvo
    caminho_csv = get_ocorrencias_csv_path()
    df = pd.read_csv(caminho_csv, sep=',', encoding='utf-8').sort_values(by=['Data', 'Num. Autorização'], ascending=True).drop_duplicates()
    return df.to_dict('records') # Retorna uma lista de dicionários para facilitar o uso no template/gerador


def gerar_planilha_excel(dados_autorizacoes):
    # Converte os dados de volta para DataFrame (se necessário)
    df = pd.DataFrame(dados_autorizacoes)

    # Cria um objeto BytesIO na memória para servir o arquivo
    output = io.BytesIO()

    # Salva o DataFrame no objeto BytesIO
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, sheet_name='Autorizacoes', index=False)

    output.seek(0)
    return output


def gerar_oficio_html(dados_empresa, dados_autorizacoes):
    """
    Renderiza o template Jinja para um string HTML.

    Args:
        dados_empresa (dict): Dados da empresa para o template.
        dados_autorizacoes (dict): Lista de autorizações para o template.

    Returns:
        str: O conteúdo HTML renderizado.
    """
    # 1. Renderiza o template HTML
    html_string = render_template(
        'oficio_esclarecimentos.html',
        empresa=dados_empresa,
        autorizacoes=dados_autorizacoes
    )

    # 2. Retorna a string HTML
    return html_string

def verificar_status_autorizacoes(aut_ref_csv):
    """
    Verifica se todas as autorizações de referência estão contidas
    na lista de autorizações já processadas/concluídas.

    Args:
        aut_ref_csv (str): Caminho OBRIGATÓRIO para o arquivo CSV com as autorizações de referência.

    Returns:
        tuple: (bool, str) - Booleano de status e mensagem de erro (ou string vazia).
    """

    # 1. Carrega as Autorizações de Referência com tratamento de erro
    try:
        # Usa o get_project_path para resolver o caminho
        df_ref = pd.read_csv(get_project_path(aut_ref_csv))

        # Converte para SET para otimizar a comparação
        autorizacoes_ref_set = set(df_ref['numero_autorizacao'].tolist())

        if not autorizacoes_ref_set:
            # Caso o arquivo seja encontrado, mas esteja vazio
            return (False, "Erro: Arquivo de referência de autorizações está vazio.")

    except FileNotFoundError:
        # Erro específico se o arquivo não for encontrado no caminho resolvido
        return (False, "Erro: Ofício não importado (Arquivo de referência CSV não encontrado).")
    except Exception as e:
        # Captura outros erros de leitura do CSV (formato, colunas faltando, etc.)
        return (False, f"Erro ao processar arquivo de referência: {str(e)}")

    # 2. Carrega as Autorizações Concluídas/Processadas
    try:
        # Assume que esta função é robusta ou tratada em outro lugar
        autorizacoes_concluidas_set = set(get_authorizations_with_occurrences()[0])
    except Exception as e:
        # Caso a função de obtenção de concluídas falhe
        return (False, f"Erro ao buscar autorizações concluídas: {str(e)}")

    # 3. Lógica de Verificação (Subconjunto)
    # Se TODAS as autorizações de referência estão nas concluídas.
    if autorizacoes_ref_set.issubset(autorizacoes_concluidas_set):
        return (True)  # Concluído com sucesso (status True e mensagem vazia)

    # Se há pendências
    return (False)

def formatar_num_autorizacao(num_auth):
    """Formata número de autorização: 998469561934495 -> 998.469.561.934.495"""
    num_str = str(int(num_auth))  # Remove zeros à esquerda e converte para int
    # Adiciona pontos a cada 3 dígitos da direita para esquerda
    return '.'.join([num_str[max(0, i-3):i] for i in range(len(num_str), 0, -3)][::-1])


def formatar_valor_moeda(valor):
    """Formata valor em reais: 15.36 -> R$ 15,36"""
    try:
        val_float = float(valor)
        return f"R$ {val_float:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (ValueError, TypeError):
        return str(valor)


def extrair_dados_oficio_do_pdf(oficio_path_or_dir: Union[str, Path]) -> List[dict]:
    """
    Extrai o número do ofício do texto da primeira página de um PDF
    e a referência SEI do nome do arquivo.

    Pode receber o caminho de um arquivo PDF individual ou o caminho de um diretório.

    Args:
        oficio_path_or_dir: O caminho (string ou objeto Path) para o arquivo PDF
                            ou o diretório contendo os arquivos.

    Returns:
        Uma lista de dicionários, cada um contendo 'numero_oficio' e 'referencia_SEI'
        para cada arquivo PDF encontrado.
    """
    # Garante que a entrada seja um objeto Path
    oficio_path_or_dir = Path(oficio_path_or_dir)
    all_results = []

    # 1. Validação e Identificação dos arquivos PDF
    if not oficio_path_or_dir.exists():
        print(f"ERRO: Caminho não encontrado: {oficio_path_or_dir}")
        return []

    if oficio_path_or_dir.is_file():
        # Se for um arquivo, processa apenas ele (se for PDF)
        if oficio_path_or_dir.suffix.lower() == ".pdf":
            pdf_files = [oficio_path_or_dir]
        else:
            print(f"AVISO: O arquivo não é um PDF e será ignorado: {oficio_path_or_dir}")
            return []
    else:
        # Se for um diretório, lista todos os arquivos PDF
        pdf_files = sorted([
            p for p in oficio_path_or_dir.iterdir() if p.suffix.lower() == ".pdf"
        ])
        if not pdf_files:
            print(f"AVISO: Nenhum arquivo PDF encontrado em: {oficio_path_or_dir}")
            return []

    # 2. Loop de Processamento (Lógica de extração movida para dentro do loop)
    for pdf_path in pdf_files:
        dados_oficio = {
            'caminho_arquivo': str(pdf_path),
            'numero_oficio': 'Não encontrado',
            'referencia_SEI': 'Não encontrado'
        }

        # 2a. Extração da Referência SEI do nome do arquivo
        nome_arquivo = pdf_path.name

        # Padrão regex: 'SEI_' seguido por (digitos) _
        padrao_sei = r'SEI_(\d+)_'
        match_sei = re.search(padrao_sei, nome_arquivo)

        if match_sei:
            dados_oficio['referencia_SEI'] = match_sei.group(1)

        # 2b. Extração do Número do Ofício do texto do PDF
        try:
            reader = PdfReader(pdf_path)

            if reader.pages:
                # Assume que o número do ofício está na primeira página (Índice 0)
                texto_pagina_1 = reader.pages[0].extract_text()

                # Padrão regex: 'OFÍCIO Nº ' seguido por tudo até a quebra de linha
                padrao_oficio = r'OFÍCIO\sNº\s(.*?)(?:\n|$)'
                match_oficio = re.search(padrao_oficio, texto_pagina_1, re.IGNORECASE)

                if match_oficio:
                    # Captura o texto do grupo 1 e remove espaços extras
                    dados_oficio['numero_oficio'] = match_oficio.group(1).strip()

        except PdfReadError:
            print(f"AVISO: {nome_arquivo}: Não foi possível ler o PDF (corrompido/criptografado).")
        except Exception as e:
            # Captura outros erros de leitura ou processamento de texto
            print(f"AVISO: {nome_arquivo}: Erro durante o processamento do texto: {e}")

        all_results.append(dados_oficio)

    return all_results

def get_job_queue(project_id):
    """
    Simula a recuperação do objeto Queue associado ao processamento
    ativo do projeto.
    """
    # Exemplo: Se você estiver usando um dict global 'ACTIVE_JOBS'
    # return ACTIVE_JOBS.get(project_id, {}).get('queue')
    # Por enquanto, retorna None ou levanta erro se o job não estiver rodando.
    return None # Substitua pela sua lógica de recuperação da fila

# Constantes para Sincronização
SUCCESS_SIGNAL = "PROCESSAMENTO_SUCESSO_ARQUIVO_PRONTO"
FAILURE_SIGNAL = "PROCESSAMENTO_FALHA"
MAX_WAIT_TIME_SECONDS = 10000

import queue
from threading import Thread
from typing import Dict, Optional
# Importe a função worker que você acabou de reescrever:


# Dicionário global para armazenar as filas de comunicação
# Chave: ID do Projeto | Valor: Fila (queue.Queue)
WORKER_QUEUE: Dict[str, queue.Queue] = {}


def start_worker_thread(project_id: str):
    """
    Inicia uma nova thread para executar o trabalho pesado (process_pdf_job).
    Armazena a fila de comunicação globalmente.
    """
    # 1. Cria a fila de comunicação
    if project_id not in WORKER_QUEUE:
        WORKER_QUEUE[project_id] = queue.Queue()

    q = WORKER_QUEUE[project_id]

    # 2. Cria e inicia a Thread
    worker_args = (project_id, q)
    worker_thread = Thread(target=process_pdf_job, args=worker_args)
    worker_thread.daemon = True  # Permite que o programa saia se a thread estiver rodando
    worker_thread.start()

    # Retorna o objeto thread (opcional)
    return worker_thread


def get_job_queue(project_id: str) -> Optional[queue.Queue]:
    """
    Retorna a fila de comunicação do worker para o projeto especificado.
    """
    return WORKER_QUEUE.get(project_id)

import queue
import time
import shutil
import pandas as pd
import os
import json
from pathlib import Path
from typing import List, Tuple, Optional, Set
from collections import defaultdict

# 🚨 Importações do seu projeto que o Worker precisa:
# from utils.project_manager import get_project_paths
# from utils.pdf_processor import merge_pdfs, convert_pdf_to_images_and_map, clean_digits
# from utils.db_manager import consultar_autorizacoes
# from utils.formatting import formatar_num_autorizacao, formatar_valor_moeda
# from config import logger # Seu logger de sistema

# Constantes de Sincronização
SUCCESS_SIGNAL = "PROCESSAMENTO_SUCESSO_ARQUIVO_PRONTO"
FAILURE_SIGNAL = "PROCESSAMENTO_FALHA"


def process_pdf_job(project_id, q: queue.Queue):
    """
    Função Worker real executada numa thread separada para o processamento pesado:
    Mesclagem, Conversão/OCR, Classificação e Consulta ao Banco de Dados.
    """
    paths = get_project_paths(project_id)
    current_user_login = 'WorkerThread'  # O Worker opera sem contexto de usuário logado

    # Log de Sistema (arquivo)
    logger.info(f"[Worker] Iniciando job de processamento para projeto {project_id}")

    # Variáveis para garantir que existam no final, mesmo que vazias
    lista_ref_set: Set[str] = set()
    mapped_auths_set: Set[str] = set()
    execution_failed = False

    try:
        q.put("Iniciando Verificações...")
        input_files = list(paths.pdf_input_dir.glob('*.pdf'))
        total_pdfs = len(input_files)

        if total_pdfs == 0:
            msg = "erro: Nenhum PDF de processo encontrado."
            logger.warning(f"[Worker] {msg}")
            q.put(msg)
            q.put(FAILURE_SIGNAL)
            return

        # ----------------------------------------------------------------------
        # 1. PRÉ-PROCESSAMENTO: Obter Referências do Ofício (se disponíveis)
        # ----------------------------------------------------------------------
        if paths.aut_ref_csv.exists():
            try:
                df_ref = pd.read_csv(paths.aut_ref_csv)
                lista_ref_set = {clean_digits(x) for x in df_ref["numero_autorizacao"] if len(clean_digits(x)) == 15}
                logger.info(f"[Worker] Referências do Ofício carregadas: {len(lista_ref_set)}")
            except Exception as e:
                logger.warning(f"[Worker] Erro ao carregar aut_ref_csv: {e}. Prosseguindo sem referências.",
                               exc_info=True)
                lista_ref_set = set()

        # Preparação de diretórios
        shutil.rmtree(paths.images_dir, ignore_errors=True)
        paths.images_dir.mkdir(parents=True, exist_ok=True)

        q.put(f"Mesclando {total_pdfs} PDFs...")

        # ----------------------------------------------------------------------
        # 2. MESCLAGEM DE PDFs (substituindo o time.sleep(2))
        # ----------------------------------------------------------------------
        merged_path = paths.merged_pdf
        page_map_data = merge_pdfs(merged_path, paths.pdf_input_dir)  # Chamar a função real

        # Salvar o mapa de páginas (necessário para a próxima etapa e para auditoria)
        with open(paths.pagina_map_json, "w", encoding="utf-8") as f:
            json.dump(page_map_data, f)

        total_pages = len(page_map_data)
        q.put(f"Mesclagem concluída. {total_pages} páginas.")

        # ----------------------------------------------------------------------
        # 3. CONVERSÃO E OCR (substituindo o loop for simulado)
        # ----------------------------------------------------------------------
        q.put(f"Iniciando Conversão para Imagens e OCR ({total_pages} páginas)...")

        # Implementação da função de callback para atualização de status em tempo real
        def update_progress(current, total, context=None):
            q.put(f"Convertendo Página {current}/{total}")
            q.put(f"{current}/{total}")  # Mensagem de progresso numérico

        final_mappings_csv = convert_pdf_to_images_and_map(
            merged_path,
            paths.images_dir,
            pagina_map=page_map_data,
            lista_autorizacoes_ref=lista_ref_set,
            max_dpi=300,
            progress_callback=update_progress
        )

        q.put("Conversão para Imagens e Mapeamento (OCR) Concluídos.")

        # ----------------------------------------------------------------------
        # 4. CLASSIFICAÇÃO E CONSULTA AO BANCO DE DADOS
        # ----------------------------------------------------------------------

        # 4.1. Leitura do Mapeamento (Todas as encontradas no PDF)
        mapped_images_df = pd.read_csv(str(paths.mappings_csv))
        mapped_auths_set = set(mapped_images_df['autorizacao_final'].unique())

        # 4.2. Classificação: Positivas, Exóticas e Negativas
        set_A_mapeadas = set(str(x) for x in mapped_auths_set if x)  # Filtra Nulos/Vazios
        set_B_referencia = set(str(x) for x in lista_ref_set if x)

        auths_exoticas_set = set_A_mapeadas - set_B_referencia
        auths_negativas_set = set_B_referencia - set_A_mapeadas
        auths_positivas_set = set_A_mapeadas.intersection(set_B_referencia)

        logger.info(
            f"[Worker] Classificação - Positivas: {len(auths_positivas_set)}, Negativas: {len(auths_negativas_set)}, Exóticas: {len(auths_exoticas_set)}")

        # 4.3. Consulta ao Banco de Dados
        authorizations_to_query = list(mapped_auths_set | lista_ref_set)

        if authorizations_to_query:
            total_query = len(authorizations_to_query)
            q.put(f"Consultando Banco de Dados ({total_query} itens)...")

            output_filename = "dados_autorizacoes_detalhados.csv"
            output_path = paths.images_dir / output_filename

            df_resultado = consultar_autorizacoes(authorizations_to_query)

            if not df_resultado.empty:
                df_resultado.to_csv(output_path, index=False, encoding="utf-8-sig")
                q.put("Consulta ao Banco e salvamento do detalhamento concluídos.")

                # --- 4.4. PRÉ-PREENCHIMENTO DAS AUTORIZAÇÕES NEGATIVAS (Worker Logic) ---
                # Adiciona automaticamente a ocorrência padrão para autorizações sem documentação (negativas)
                q.put("Iniciando pré-preenchimento de Autorizações Negativas...")
                logger.info("[Worker] Iniciando pré-preenchimento de autorizações negativas.")

                try:
                    ocorrencias_csv_path = paths.output_dir / "autorizacoes_ocorrencias.csv"

                    # --- 1. PREPARAÇÃO DE DADOS ---
                    # Conversão de Data/Hora (Garantindo robustez)
                    df_resultado['Data/Hora_dt'] = pd.to_datetime(df_resultado['Data/Hora'], errors='coerce')

                    # Simplifica a data para o formato 'DD/MM/AAAA'
                    # .dropna() para ignorar datas inválidas se errors='coerce' foi usado
                    df_resultado.dropna(subset=['Data/Hora_dt'], inplace=True)
                    df_resultado['Data_Simplificada'] = df_resultado['Data/Hora_dt'].dt.strftime('%d/%m/%Y')

                    # Cria o dicionário de mapeamento {Num. Autorização: Data Simplificada}
                    data_autorizacao_map = df_resultado[['Num. Autorização', 'Data_Simplificada']] \
                        .drop_duplicates(subset=['Num. Autorização']) \
                        .set_index('Num. Autorização')['Data_Simplificada'] \
                        .to_dict()

                    # Pré-calcula a soma do Valor Total
                    # Garante que 'Valor Pago pelo MS' é numérico para somar
                    df_resultado['Valor Pago pelo MS'] = pd.to_numeric(
                        df_resultado['Valor Pago pelo MS'].astype(str).str.replace(',', '.', regex=False),
                        errors='coerce'
                    ).fillna(0)

                    df_somas = df_resultado.groupby('Num. Autorização')['Valor Pago pelo MS'].sum().reset_index()
                    somas_autorizacoes = df_somas.set_index('Num. Autorização')['Valor Pago pelo MS'].to_dict()

                    ocorrencia_padrao = 'Ausência de toda a documentação solicitada (art 22 e 36)'

                    # --- 2. CARREGAMENTO E NORMALIZAÇÃO DO CSV DE OCORRÊNCIAS ---
                    if ocorrencias_csv_path.exists():
                        df_ocorrencias = pd.read_csv(str(ocorrencias_csv_path))
                    else:
                        df_ocorrencias = pd.DataFrame(
                            columns=['Data', 'Num. Autorização', 'Ocorrências', 'Valor pago pelo MS']
                        )

                    # NORMALIZAÇÃO: Cria uma coluna auxiliar para checar duplicidade
                    # É CRÍTICO lidar com NaNs/nulos na coluna original antes de string ops
                    df_ocorrencias['Num. Autorização Norm'] = (
                        df_ocorrencias['Num. Autorização']
                        .fillna('')
                        .astype(str)
                        .str.replace('.', '', regex=False)
                        .str.replace(r'[^\d]', '', regex=True)  # Remove qualquer caractere não-dígito (mais seguro)
                    )

                    # Cria um set de autorizações JÁ EXISTENTES no CSV (em formato normalizado)
                    auths_existentes_norm = set(df_ocorrencias['Num. Autorização Norm'].dropna())

                    # Remove a coluna auxiliar
                    df_ocorrencias = df_ocorrencias.drop(columns=['Num. Autorização Norm'])

                    # --- 3. CONSTRUÇÃO DOS NOVOS REGISTROS ---
                    registros_negativas_a_adicionar = []

                    for auth_neg in auths_negativas_set:
                        # Garante que a autorização é tratada como string para busca
                        auth_neg_str = str(auth_neg)

                        # Normaliza a autorização negativa atual para checagem
                        auth_neg_norm = auth_neg_str.replace('.', '').replace(r'[^\d]', '', regex=True)

                        # CHECAGEM PRINCIPAL: Só adiciona se o número normalizado NÃO existir no CSV
                        if auth_neg_norm and auth_neg_norm not in auths_existentes_norm:
                            # Busca data e valor, usando 0.0 se não encontrado
                            data_simples = data_autorizacao_map.get(auth_neg_str, '')
                            valor_pago = somas_autorizacoes.get(auth_neg_str, 0.0)

                            registros_negativas_a_adicionar.append({
                                'Data': data_simples,
                                # Formata para o padrão visual esperado no CSV final
                                'Num. Autorização': formatar_num_autorizacao(auth_neg),
                                'Ocorrências': ocorrencia_padrao,
                                'Valor pago pelo MS': formatar_valor_moeda(valor_pago)
                            })

                    # --- 4. SALVAMENTO E RELATÓRIO ---
                    if registros_negativas_a_adicionar:

                        df_negativas_novas = pd.DataFrame(registros_negativas_a_adicionar)

                        # Concatena as novas linhas com as existentes (Novas no topo/fim, dependendo da preferência)
                        # Manter as novas no topo (como o original fazia, via concat [novas, existentes])
                        df_ocorrencias_final = pd.concat([df_negativas_novas, df_ocorrencias], ignore_index=True)

                        # Salva o CSV atualizado
                        df_ocorrencias_final.to_csv(str(ocorrencias_csv_path), index=False, encoding='utf-8-sig')

                        logger.info(
                            f"[Worker] Autorizações negativas pré-preenchidas. Total adicionado: {len(registros_negativas_a_adicionar)}"
                        )
                        q.put(
                            f"Pré-preenchimento concluído: {len(registros_negativas_a_adicionar)} negativas adicionadas.")
                    else:
                        logger.info("[Worker] Nenhuma nova autorização negativa encontrada para pré-preenchimento.")
                        q.put("Nenhuma nova autorização negativa precisou ser pré-preenchida.")

                # 🔴 Captura exceções ESPECÍFICAS do pré-preenchimento
                except Exception as e:
                    logger.error(f"[Worker] Erro CRÍTICO no pré-preenchimento de negativas: {e}", exc_info=True)
                    # Envia o alerta para a fila, mas permite que o worker continue se possível (se for um erro não-fatal)
                    q.put("Alerta: Falha no pré-preenchimento de negativas. Verifique os logs.")
                except Exception as e:
                    logger.warning(f"[Worker] Erro ao pré-preencher negativas: {e}", exc_info=True)
                    q.put("Alerta: Falha no pré-preenchimento de negativas.")
            else:
                q.put("Alerta: Consulta ao banco retornou um DataFrame vazio.")
        else:
            q.put("Nenhuma autorização para consultar no banco de dados.")

        # ----------------------------------------------------------------------
        # 5. FINALIZAÇÃO E SINALIZAÇÃO
        # ----------------------------------------------------------------------

        q.put("Processamento concluído")

        # 🟢 Ponto Chave: Envie o sinal de sucesso
        q.put(SUCCESS_SIGNAL)

        logger.info(f"[Worker] Job finalizado com sucesso para projeto {project_id}")

    except Exception as e:
        error_msg = f"erro: Falha no processamento: {str(e)}"
        logger.error(f"[Worker] {error_msg}", exc_info=True)
        q.put(error_msg)
        # 🔴 Sinalize falha
        q.put(FAILURE_SIGNAL)
        execution_failed = True

    # Opcional: Atualizar o metadata.json com o resultado final do Worker
    from utils.project_manager import update_project_metadata # Adicionar no topo
    update_project_metadata(
        project_path=paths.project_root,
        current_user=current_user_login,
        action="Processamento Worker Finalizado",
        status="Concluído" if not execution_failed else "Falha no Processamento"
    )


import pandas as pd
import json
import traceback
from functools import partial
from flask import (
    session,
    flash,
    redirect,
    url_for,
    current_app  # Necessário para rodar o worker em contexto real
)
from threading import Thread  # Assumindo uso de threading para workers


# Importações mockadas necessárias (adapte conforme seu projeto)
# from . import main_bp
# from utils.project_manager import get_project_path, get_current_projeto_id, update_project_metadata
# from utils.pdf_processor import extrair_autorizacoes_oficio, clean_digits, merge_pdfs
# from utils.db_manager import consultar_autorizacoes, formatar_num_autorizacao, formatar_valor_moeda
# from config import logger
# from worker_manager import start_worker_thread # Necessário: inicia o worker real

# Importar o worker (Apenas para referência, o worker deve ser importado onde for executado)
# from worker_jobs import process_pdf_job
# from worker_manager import start_worker_thread, get_job_queue