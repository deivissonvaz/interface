import os
import shutil
import uuid
import json
from pathlib import Path
from flask import session
from typing import Optional

# --- Constantes de Diretório ---
# 1. Diretório Base (Root do Repositório - onde config.py e app.py estão)
BASE_DIR = Path(__file__).resolve().parent
PROJECT_METADATA_FILENAME = "metadata.json"

# 2. Diretório Raiz dos Projetos (Onde as pastas de sessão são salvas)
PROJECTS_ROOT_DIR = BASE_DIR / "projects"
# Nota: A criação é garantida no app.py, mas a definição é aqui.

# 3. Subdiretórios Padrão
PDF_INPUT_SUBDIR = "input_pdfs"
OFFICIO_SUBDIR = "oficio_ref"
IMAGES_SUBDIR = "images"

# 4. Arquivo de Configuração de Sessão (Opcional, se precisar de dados persistentes por sessão)
GLOBAL_CONFIG_FILE = BASE_DIR / "global_config.json"

# Lista de ocorrências padrão para o Dual List Box
OPCOES_OCORRENCIAS = [
 'Sem ocorrências',
 'Ausência de toda a documentação solicitada (art 22 e 36)',
 'Assinatura do paciente no cupom vinculado não conforme o documento oficial (art 21)',
 'Nome do paciente no cupom vinculado divergente dos dados apresentados na receita.',
 'Cupom vinculado assinado por terceiros, sem comprovação de representação legal (procuração e/ou declaração).',
 'Assinatura do procurador e /ou responsável legal no cupom vinculado não conforme o documento oficial',
 'Ausência da assinatura no cupom vinculado (art 19,III)',
 'Ausência do endereço do paciente no cupom vinculado (no ato da dispensação do medicamento) (art 19, IV)',
 'Cupom vinculado ausente (art 22)',
 'Cupom vinculado ilegível (art 22)',
 'Cupom vinculado assinado, porém o paciente não é alfabetizado (art 20)',
 'Cupom vinculado assinado pelo paciente menor de idade (art 25,IV)',
 'Cupom vinculado com endereço do paciente divergente do apresentado na receita',
 'Informações do cupom vinculado divergem da apresentada no sistema autorizador de vendas',
 'Ausência de comprovante de estorno após 07 dias',
 'Cupom fiscal ausente (art 22)',
 'Cupom fiscal ilegível (art 22)',
 'Cupom fiscal diverge com o cupom vinculado (art 17, 48, III e 49,II)',
 'Informações do cupom fiscal divergentes das apresentadas no cupom vinculado.',
 'Documento de identificação do paciente ilegível (art 21,I)',
 'Nome do paciente diverge do apresentado no cupom vinculado',
 'Documento de identificação do paciente incompleto (art 21, I) - Frente',
 'Documento de identificação do paciente incompleto (art 21, I) - Verso',
 'Documento de identificação do paciente ausente (art 21, I)',
 'Documento do procurador ou representante legal ausente (art 25 ,II)',
 'Documento do procurador ou representante legal ilegível (art 25 ,II)',
 'Documento do procurador ou representante legal incompleta (art 25 ,II)',
 'Ausência de procuração e/ou declaração.',
 'Ausência de reconhecimento de firma das assinaturas na procuração, em cartório (art 25, III)',
 'Procuração com data posterior ao dia da autorização',
 'Procuração ilegível (art 25)',
 'Procuração incompleta (art 25)',
 'Ausência da impressão digital ou assinatura do paciente/outorgante na procuração',
 'Ausência de endereço da instituição de atendimento na receita médica (ART 21, II)',
 'Ausência da assinatura do médico (art 21,II)',
 'Ausência da data de emissão da receita médica (art 23)',
 'Ilegibilidade da data de emissão da receita médica (art 23)',
 'Receita médica vencida',
 'Data da receita divergente da informada ao sistema autorizador',
 'Receita médica ausente (art 21, II)',
 'Receita médica ilegível (art 21, II)',
 'Ilegibilidade do endereço do paciente na receita médica',
 'Ausência de endereço do paciente na receita médica (no ato da dispensação do medicamento) (art 21, II, c/c § 1)',
 'Ausência do CRM (art 17 e 47, IV)',
 'CRM ilegível',
 'Nome do médico ausente (art 17 e 47, IV)',
 'Nome do médico ilegível(art 17 e 47, IV)',
 'Ausência do nome do paciente na receita médica (art 21)',
 'Nome do paciente na receita médica diferente do documento apresentado.',
 'Receita médica rasurada',
 'Receita médica com CRM do médico diferente do apresentado no sistema autorizador de vendas (art 17 e 47,IV)',
 'Dispensado medicamento não prescrito na receita médica (art 21,II)',
 'Dispensado fralda geriátrica para paciente com idade inferior a 60 anos. Ausência de CID e/ou relatório justicando o uso de fralda geriátrica.',
 'Troca de dosagem do medicamento no receituário',
 'Ausência de dosagem do medicamento no receituário',
 'Dispensado medicamento em quantidade superior ao prescrito na receita médica',
 'Número do cupom fiscal divergente do lançado no sistema autorizador de vendas']


# --- Estrutura de Caminhos de Projeto ---
class ProjectPaths:
    """
    Uma classe para conter e gerar todos os caminhos para um único projeto.
    ALINHADA COM A ESTRUTURA DO ZIP (metadata.json na raiz do projeto).
    """

    def __init__(self, project_id: str):
        self.config = None
        self.project_id: str = project_id

        # --- Diretório Raiz do Projeto ---
        self.project_root: Path = PROJECTS_ROOT_DIR / project_id
        # CORREÇÃO: Alinhado com a estrutura do ZIP (metadata.json na RAIZ)
        self.project_metadata_filename: Path = self.project_root / "metadata.json"

        # --- Subdiretórios de Input ---
        self.input_dir: Path = self.project_root / "input"
        self.pdf_input_dir: Path = self.input_dir / "pdf_processo"
        self.oficio_pdf_path: Path = self.input_dir / "oficio_dir"
        self.aut_ref: Path = self.input_dir / "autorizacoes_ref_csv"
        self.merged_dir: Path = self.input_dir / "pdf_unico"
        self.merged_pdf: Path = self.merged_dir / "processo_unificado.pdf"

        # --- Subdiretórios de Output ---
        self.output_dir: Path = self.project_root / "output"
        self.images_dir: Path = self.output_dir / "paginas_convertidas_padrao"

        # --- Arquivos de Mapeamento e Estado ---
        self.mappings_csv: Path = self.images_dir / "mapeamento_paginas.csv"
        self.aut_ref_csv: Path = self.aut_ref / "autorizacoes_ref.csv"
        self.pagina_map_json: Path = self.input_dir / "pagina_map.json"

        # Lista de todos os **DIRETÓRIOS** que devem ser criados
        self.all_dirs = [
            self.project_root,
            self.input_dir,
            self.pdf_input_dir,
            self.aut_ref,
            self.merged_dir,
            self.output_dir,
            self.images_dir,
            self.oficio_pdf_path
        ]

    # Adicionando um método de conveniência, se ainda não existir
    def create_dirs(self):
        for path in self.all_dirs:
            path.mkdir(parents=True, exist_ok=True)






