import datetime
import re
import os
import shutil
import time
import threading
import json
import queue
import logging  # [NOVO] Biblioteca de Logging
from queue import Queue
import uuid
import io  # Necessário para I/O em memória (ZIP, CSV)
import zipfile  # Necessário para compactar/descompactar
import tempfile
import traceback  # Necessário para log de erros
import pandas as pd  # Necessário para manipulação de CSVs
from pathlib import Path
from typing import Optional, Dict
from collections import defaultdict
from functools import partial
from flask import request, abort, send_file,current_app,flash, redirect, url_for
from werkzeug.utils import secure_filename
from pdf_processor import extrair_autorizacoes_oficio, merge_pdfs, convert_pdf_to_images_and_map
from utils import (clean_digits, normalize_text, pixmap_to_pil, similar_autorizacao, progress_callback_to_queue,
                   get_paths, create_new_project, delete_project, get_project_paths,
                   get_current_projeto_id, _remover_com_forca, PROGRESS_QUEUES, get_project_path,
                   get_base_autorizacao_data, get_ocorrencias_csv_path, set_project_name, get_project_details,
                   load_config, salvar_config, is_valid_cnpj, slugify, load_metadata, log_action, get_safe_user_id,
                   get_project_content_summary, get_project_name_from_zip, resolve_project_metadata_from_disk,
                   update_project_metadata, update_project_id_and_metadata, rename_project_directory,
                   rename_or_replace_project_directory, verificar_status_autorizacoes,
                   get_authorizations_with_occurrences, gerar_planilha_excel,
                   carregar_dados_autorizacoes, gerar_oficio_html, formatar_num_autorizacao,
                   formatar_valor_moeda, extrair_dados_oficio_do_pdf, get_job_queue, start_worker_thread,
                   process_pdf_job)
from consulta_autorizacoes import consultar_autorizacoes, buscar_dados_empresa, buscar_razao_social_por_cnpj
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, Response, send_file, \
    send_from_directory
from config import (
    ProjectPaths, OPCOES_OCORRENCIAS,
    PDF_INPUT_SUBDIR, OFFICIO_SUBDIR,
    BASE_DIR, PROJECTS_ROOT_DIR  # Diretórios base/raiz
)
# Importe as funções do Flask-Login
from flask_login import login_required, current_user
# Se você precisa do admin_required aqui, importe-o diretamente
from routes.auth_routes import admin_required


# --- [NOVO] Configuração de Log ---
# Cria um logger específico para este módulo
logger = logging.getLogger(__name__)

main_bp = Blueprint('main', __name__)

# --- Rotas Principais do Fluxo de Trabalho (Consolidado) ---

@main_bp.route("/")
@login_required  # Garante que apenas usuários logados vejam a Home
def index():
    """Rota principal: Exibe o status do projeto ATUAL e o formulário de importação."""

    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        # Log de Sistema (arquivo)
        logger.info(f"Usuário {user_id} acessou index, mas sem projeto ativo. Redirecionando para seleção.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO', 'Dashboard', f'Acesso negado: Sem projeto ativo. User ID: {user_id}')
        return redirect(url_for('main.selecionar_projeto'))

    try:
        paths = get_project_path(project_id)

        metadata_path = PROJECTS_ROOT_DIR / project_id / "metadata.json"
        metadata_path = str(metadata_path)
        metadata = load_metadata(metadata_path=metadata_path)

        # Verifica o status dos arquivos no projeto ativo
        images_count = len([p for p in paths.images_dir.iterdir() if
                            p.suffix.lower() in (".jpg", ".jpeg", ".png")]) if paths.images_dir.exists() else 0

        pdf_input_selected = paths.pdf_input_dir.exists() and any(paths.pdf_input_dir.glob("*.pdf"))
        oficio_selected = paths.oficio_pdf_path.exists() and any(paths.oficio_pdf_path.glob("*.pdf"))

        # Log de Sistema (arquivo)
        logger.info(f"Dashboard carregado para projeto {project_id}. Imagens processadas: {images_count}")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO', 'Dashboard',
                   f'Dashboard carregado. Projeto ID: {project_id}. Imagens: {images_count}. User ID: {user_id}')

        context = {
            'project_id': project_id,
            'project_root': str(paths.project_root.relative_to(BASE_DIR)),
            'pdf_input_selected': pdf_input_selected,
            'oficio_selected': oficio_selected,
            'images_dir': str(paths.images_dir.relative_to(PROJECTS_ROOT_DIR)),
            'images_count': images_count,
            'mapping_exists': paths.mappings_csv.exists(),
            'metadata': metadata,
        }
        return render_template('index.html', **context)

    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao carregar index para projeto {project_id}: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO', 'Dashboard',
                   f'Falha ao carregar dashboard. Projeto ID: {project_id}. Erro: {e}. User ID: {user_id}')
        flash("Ocorreu um erro ao carregar o painel do projeto.", "danger")
        return redirect(url_for('main.selecionar_projeto'))


@main_bp.route('/selecionar-projeto')
@login_required
def selecionar_projeto():
    # Certifique-se de que nenhum projeto ativo seja mantido ao entrar aqui.
    session.pop('project_id', None)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    # Log de Sistema (arquivo)
    logger.info(f"Usuário {user_id} acessou a tela de seleção de projetos.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('ACESSO', 'Seleção de Projeto', f'Tela de seleção de projetos acessada. User ID: {user_id}')

    # Você precisará de um template chamado 'selecionar_projeto.html'
    return render_template('selecionar_projeto.html')


@main_bp.route('/new_project', methods=['GET'])
@login_required
def new_project_form():
    """Exibe o template HTML para nomear o projeto e registra o acesso."""

    user_id = get_safe_user_id()

    # Log de Auditoria (DB) - Padrão 3 argumentos CORRIGIDO
    log_action('ACESSO', 'Formulário Criação Projeto',
               f'Acesso à página de criação de novo projeto. User ID: {user_id}')

    # Log de Sistema (Arquivo)
    logger.info(f"Usuário {user_id} acessou o formulário de novo projeto.")

    return render_template('new_project.html')


@main_bp.route('/new_project', methods=['POST'])
@login_required
def new_project():
    """
    Recebe dados do formulário, cria um novo projeto, define-o como ativo
    na sessão e registra logs de auditoria/sistema (3 argumentos).
    """
    user_id = get_safe_user_id()
    action = 'CRIAR_PROJETO'
    resource = 'Projeto'

    # --- 1. Obter dados do formulário POST e limpar ---
    project_name = request.form.get('project_name', '').strip()
    nup_sei = clean_digits(request.form.get('nup_sei', ''))
    razao_social = request.form.get('razao_social', '').strip()
    cnpj = clean_digits(request.form.get('cnpj', ''))

    # --- 2. Validação básica ---
    if not (cnpj and nup_sei and project_name):
        log_details = f'Falha: Campos obrigatórios ausentes. User ID: {user_id}'
        logger.warning(log_details)
        # Log de Auditoria (DB) - Padrão 3 argumentos CORRIGIDO
        log_action(f'ERRO_{action}', resource, log_details)

        flash("Os campos (Nome do Projeto, CNPJ, NUP SEI) são obrigatórios.", 'danger')
        return redirect(url_for('main.new_project_form'))

    # --- 3. Validação de CNPJ ---
    if not is_valid_cnpj(cnpj):
        log_details = f'Falha: CNPJ inválido ({cnpj}). User ID: {user_id}'
        logger.warning(log_details)
        log_action(f'ERRO_{action}', resource, log_details)
        
        flash("❌ CNPJ inválido. Verifique os dígitos verificadores.", 'danger')
        return redirect(url_for('main.new_project_form'))

    # --- 4. Validação: Razão Social deve ter sido carregada do banco ---
    if not razao_social:
        log_details = f'Falha: Razão Social não carregada do CNPJ. User ID: {user_id}'
        logger.warning(log_details)
        log_action(f'ERRO_{action}', resource, log_details)
        
        flash("⚠️ Razão Social não foi carregada. Verifique se o CNPJ existe no banco de dados.", 'danger')
        return redirect(url_for('main.new_project_form'))

    # --- 5. Validação: Garantir que a razão social não é um valor de erro ---
    # Se conter textos de erro, o CNPJ não foi encontrado no banco
    if razao_social.lower() in ['não encontrado', 'erro ao carregar']:
        log_details = f'Falha: CNPJ não encontrado no banco ({cnpj}). User ID: {user_id}'
        logger.warning(log_details)
        log_action(f'ERRO_{action}', resource, log_details)
        
        flash("❌ CNPJ não encontrado no banco de dados. Por favor, verifique o CNPJ informado.", 'danger')
        return redirect(url_for('main.new_project_form'))

    # --- 6. Criar o novo projeto usando a função auxiliar ---
    try:
        project_id = create_new_project(
            nup_sei=nup_sei,
            razao_social=razao_social,
            cnpj=cnpj,
            project_name=project_name
        )

        # 7. Definir como projeto ativo na sessão
        session['project_id'] = project_id
        session['project_name'] = project_name

        # Log de Auditoria (DB) - SUCESSO - Padrão 3 argumentos CORRIGIDO
        log_details = f'Projeto criado e ativado. ID: {project_id}. Razão Social: {razao_social}. User ID: {user_id}'
        log_action(action, resource, log_details)

        # Log de Sistema (Arquivo)
        logger.info(f"Novo projeto criado e ativado: {project_id} | Razão Social: {razao_social}. User ID: {user_id}")

        flash(f"Projeto '{project_name}' criado com sucesso! ID: {project_id[:8]}...", 'success')

        return redirect(url_for('main.process_viewer_route'))

    except ValueError as ve:
        # Captura erros de validação
        log_details = f'Falha de validação: {ve}. CNPJ: {cnpj}. User ID: {user_id}'
        # Log de Auditoria (DB) - Padrão 3 argumentos CORRIGIDO
        log_action(f'ERRO_{action}', resource, log_details)
        logger.error(f"Erro de validação na criação do projeto: {ve}", exc_info=False)

        flash(f"Erro de validação: {ve}", 'danger')
        return redirect(url_for('main.new_project_form'))

    except Exception as e:
        # Lidar com falhas críticas (I/O, permissão, etc.)
        log_details = f'Falha crítica na criação do projeto. Erro: {e.__class__.__name__}. CNPJ: {cnpj}. User ID: {user_id}'
        # Log de Auditoria (DB) - Padrão 3 argumentos CORRIGIDO
        log_action(f'ERRO_{action}', resource, log_details)
        logger.critical(f"Falha crítica ao criar o projeto {cnpj}: {e}", exc_info=True)

        flash(f"Erro ao criar o projeto: {e}", 'danger')
        return redirect(url_for('main.list_projects'))


@main_bp.route('/buscar_razao_social', methods=['POST'])
@login_required
def buscar_razao_social():
    """
    Endpoint AJAX para buscar a razão social de uma empresa pelo CNPJ.
    Retorna JSON com a razão social ou uma mensagem de erro.
    """
    try:
        data = request.get_json()
        cnpj = data.get('cnpj', '').strip()
        
        if not cnpj or len(cnpj) != 14:
            return {'success': False, 'razao_social': None, 'error': 'CNPJ inválido'}, 400

        razao_social = buscar_razao_social_por_cnpj(cnpj)
        
        if razao_social:
            return {'success': True, 'razao_social': razao_social}, 200
        else:
            return {'success': False, 'razao_social': None, 'error': 'CNPJ não encontrado'}, 404
    
    except Exception as e:
        logger.error(f"Erro ao buscar razão social: {e}", exc_info=True)
        return {'success': False, 'razao_social': None, 'error': f'Erro ao buscar: {str(e)}'}, 500


@main_bp.route('/list_projects')
@login_required
def list_projects():
    """Lista todos os projetos existentes no diretório PROJECTS_ROOT_DIR."""
    user_id = get_safe_user_id()
    projects = []

    # Log de Sistema (arquivo)
    logger.info(f"Usuário {user_id} acessou a listagem de projetos.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('ACESSO', 'Projetos', f'Listagem de projetos acessada. User ID: {user_id}')

    try:
        if PROJECTS_ROOT_DIR.exists():
            for item in PROJECTS_ROOT_DIR.iterdir():
                if item.is_dir():
                    project_id = item.name
                    try:
                        # Tenta carregar os detalhes do projeto
                        details = get_project_details(project_id)
                        projects.append({
                            'id': project_id,
                            'name': details.get('project_name', project_id),
                            'cnpj': details.get('cnpj', 'N/A') + ' - ' + details.get('razao_social', 'N/A'),
                            'nup_sei': details.get('nup_sei', 'N/A'),
                            'status': details.get('status', 'Ativo')
                        })
                    except Exception as e:
                        # Loga erro para projetos corrompidos/sem metadata
                        logger.error(f"Não foi possível carregar detalhes do projeto {project_id}: {e}")
                        projects.append({
                            'id': project_id,
                            'name': f"ERRO: {project_id}",
                            'cnpj': 'Corrompido',
                            'nup_sei': 'Corrompido'
                        })

    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao listar projetos: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_LISTAGEM', 'Projetos', f'Falha ao listar projetos: {e}. User ID: {user_id}')
        flash("Ocorreu um erro ao listar os projetos.", "danger")
        return redirect(url_for('main.index'))

    return render_template('list_projects.html', projects=projects, current_project_id=session.get('project_id'))


# Arquivo: routes/main_routes.py

@main_bp.route('/set_active_project/<string:project_id>', methods=['POST'])
@login_required
def set_active_project(project_id):
    """
    Define um projeto existente como o projeto ativo na sessão.
    Garante acesso seguro aos metadados e trata a ausência da 'razao_social'.
    """
    user_id = get_safe_user_id()
    action = 'ATIVAR_PROJETO'
    resource = 'Projeto'

    # 1. Validação de segurança e existência do diretório
    project_path = PROJECTS_ROOT_DIR / project_id
    if not project_path.is_dir():
        details = f'Falha: Tentativa de ativar projeto inexistente: {project_id}. User ID: {user_id}'
        logger.warning(details)
        log_action(f'ERRO_{action}', resource, details)  # Log de auditoria
        flash(f"Projeto '{project_id}' não encontrado.", 'danger')
        return redirect(url_for('main.list_projects'))

    try:
        # 2. Obter informações detalhadas do projeto
        details = get_project_details(project_id)  # Pode lançar exceção se o arquivo de metadados for inválido/ausente

        # 3. Acesso SEGURO aos metadados
        # Usa .get() para evitar KeyError e fornece um valor padrão ('N/D')
        razao_social = details.get('razao_social', 'N/D')
        project_name = details.get('name', project_id)  # Usa o ID como fallback

        # 4. Definir o projeto ativo na sessão
        session['project_id'] = project_id
        session['project_name'] = project_name  # Armazena o nome/ID para referência

        # 5. Log de Auditoria (DB) - SUCESSO
        log_details = f'Projeto definido como ativo. ID: {project_id}. Razão Social: {razao_social}. User ID: {user_id}'
        log_action(action, resource, log_details)

        # 6. Log de Sistema (arquivo)
        logger.info(f"Projeto ativo definido: {project_id} (Razão Social: {razao_social})")

        # 7. Mensagem de Sucesso
        flash(f"Projeto '{razao_social}' ({project_id[:8]}...) definido como ativo.", 'success')

    except Exception as e:
        # 8. Tratamento de Exceções (Falha na leitura dos detalhes/DB)
        session.pop('project_id', None)  # Limpa a sessão para evitar estado inconsistente

        # Log de Sistema (arquivo)
        logger.error(f"Erro ao definir projeto ativo: {project_id}. Erro: {e}", exc_info=True)

        # Log de Auditoria (DB) - FALHA
        log_details = f'Falha ao definir projeto ativo: {project_id}. Erro: {e.__class__.__name__}. User ID: {user_id}'
        log_action(f'ERRO_{action}', resource, log_details)

        # Mensagem Flash
        flash(f"Erro ao ativar o projeto. Verifique os metadados do projeto. ({e.__class__.__name__})", 'danger')

    # 9. Redirecionamento
    return redirect(url_for('main.index'))


@main_bp.route('/importar_processo')
@login_required
def importar_processo():
    """
    Renderiza o template de importação e carrega o estado atual dos documentos.
    Busca PDFs importados e verifica a existência do Ofício no diretório do projeto.
    Inclui logs de sistema.
    """
    project_id = None  # Inicializa para o bloco except
    razao_social = "Desconhecida"  # Inicializa para o bloco except

    try:
        project_id = get_current_projeto_id()
        paths = get_project_path(project_id)
        razao_social = get_project_details(project_id)

        # Log de Sistema (arquivo) - INÍCIO DA EXECUÇÃO
        logger.info(f"Rota /importar_processo acessada. Project ID: {project_id} (Razão Social: {razao_social})")

        # --- 1. Buscar PDFs do Processo ---
        pdfs = []
        pasta_selecionada = None

        if paths.pdf_input_dir.exists():
            pdfs_list = sorted([p for p in paths.pdf_input_dir.glob("*.pdf")])

            if pdfs_list:
                pdfs = [p.name for p in pdfs_list]
                pasta_selecionada = paths.pdf_input_dir.name

                # Log de Sistema (arquivo) - PDFs ENCONTRADOS
                logger.debug(
                    f"PDFs encontrados para importação. Quantidade: {len(pdfs)}. Pasta: {pasta_selecionada}. ID: {project_id}")
            else:
                # Log de Sistema (arquivo) - PASTA VAZIA
                logger.debug(
                    f"Pasta de PDF do processo existe, mas está vazia: {paths.pdf_input_dir}. ID: {project_id}")

        # --- 2. Buscar Ofício ---
        oficio_path = paths.input_dir / "oficio_dir"
        oficio_selecionado = None

        if oficio_path.exists():
            for p in oficio_path.iterdir():
                if p.is_file() and p.suffix.lower() == ".pdf":
                    oficio_selecionado = p.name
                    # Log de Sistema (arquivo) - OFÍCIO ENCONTRADO
                    logger.debug(f"Ofício encontrado: {oficio_selecionado}. ID: {project_id}")
                    break

        # Log de Sistema (arquivo) - SUCESSO na coleta de dados
        logger.info(
            f"Coleta de estado para renderização concluída. PDFs: {len(pdfs)}. Ofício: {'Sim' if oficio_selecionado else 'Não'}. ID: {project_id}")

        # --- 3. Renderizar Template ---
        return render_template(
            "importar_processo.html",
            pasta_selecionada=pasta_selecionada,
            oficio_selecionado=oficio_selecionado,
            pdfs_importados=pdfs
        )

    except Exception as e:
        # Log de Sistema (arquivo) - FALHA na execução
        # Mantendo o formato original que você tinha para o log de erro:
        logger.error(
            f"Erro ao carregar arquivos para importação. Project ID: {project_id} (Razão Social: {razao_social}). Erro: {e}",
            exc_info=True)

        # Renderiza o template com o estado vazio e uma mensagem de erro.
        return render_template(
            "importar_processo.html",
            pasta_selecionada=None,
            oficio_selecionado=None,
            pdfs_importados=[],
            error_message=f"Erro fatal ao carregar contexto do projeto {project_id}. Detalhes: {e}"
        )

# --- Rotas de Importação ---

@main_bp.route('/selecionar_pasta_pdf', methods=['POST'])
@login_required
def selecionar_pasta_pdf():
    """Rota POST para receber múltiplos arquivos PDF de processo."""
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        # Log de Sistema (arquivo)
        logger.warning("Tentativa de upload de PDF sem projeto ativo.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_PDF_PROCESSO', 'PDF', f'Falha: Sem projeto ativo para upload. User ID: {user_id}')
        flash('Erro: Projeto não definido.', 'danger')
        return redirect(url_for('main.importar_processo'))

    paths = get_project_path(project_id)

    files = request.files.getlist('pasta_pdf')
    if not files or not files[0].filename:
        # Log de Sistema (arquivo)
        logger.warning("Upload de PDF enviado vazio.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_PDF_PROCESSO', 'PDF', f'Upload vazio. Projeto ID: {project_id}. User ID: {user_id}')
        flash('Nenhum arquivo PDF selecionado.', 'warning')
        return redirect(url_for('main.importar_processo'))

    try:
        # Garante que a pasta de input esteja limpa e exista
        shutil.rmtree(paths.pdf_input_dir, ignore_errors=True)
        paths.pdf_input_dir.mkdir(parents=True, exist_ok=True)

        count = 0
        for file in files:
            if file and file.filename.lower().endswith('.pdf'):
                file_path = paths.pdf_input_dir / secure_filename(file.filename)
                file.save(file_path)
                count += 1

        # Log de Sistema (arquivo)
        logger.info(f"Upload de {count} PDFs realizado com sucesso para o projeto {project_id}.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_PDF_PROCESSO', 'PDF',
                   f'Sucesso. {count} arquivos carregados. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f'{count} arquivos PDF carregados com sucesso.', 'success')
    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao salvar PDFs no servidor: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_UPLOAD', 'PDF',
                   f'Falha ao salvar PDFs. Erro: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Erro interno ao salvar arquivos: {e}", "danger")

    return redirect(url_for('main.importar_processo'))


@main_bp.route('/upload_oficio', methods=['POST'])
@login_required
def upload_oficio():
    """Rota para receber e salvar o PDF de ofício no projeto."""
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        # Log de Sistema (arquivo)
        logger.warning("Tentativa de upload de Ofício sem projeto ativo.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_OFICIO', 'Ofício', f'Falha: Sem projeto ativo para upload. User ID: {user_id}')
        flash('Erro: Projeto não definido.', 'danger')
        return redirect(url_for('main.importar_processo'))

    paths = get_project_path(project_id)

    f = request.files.get("oficio_pdf")
    if not f or not f.filename:
        flash("Nenhum ofício enviado.", "danger")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_OFICIO', 'Ofício', f'Upload vazio. Projeto ID: {project_id}. User ID: {user_id}')
        return redirect(url_for("main.importar_processo"))

    try:
        oficio_dir = paths.oficio_pdf_path

        # Garante que a pasta existe e limpa PDFs antigos
        shutil.rmtree(oficio_dir, ignore_errors=True)
        oficio_dir.mkdir(parents=True, exist_ok=True)

        destino = oficio_dir / secure_filename(f.filename)

        f.save(destino)

        # Log de Sistema (arquivo)
        logger.info(f"Ofício '{f.filename}' salvo com sucesso no projeto {project_id}.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('UPLOAD_OFICIO', 'Ofício',
                   f"Ofício '{f.filename}' salvo. Projeto ID: {project_id}. User ID: {user_id}")
        flash(f"Novo ofício salvo: {destino.name}", "success")
    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao salvar ofício: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_UPLOAD', 'Ofício',
                   f"Falha ao salvar Ofício: {e}. Projeto ID: {project_id}. User ID: {user_id}")
        flash(f"Erro ao salvar ofício: {e}", "danger")

    return redirect(url_for("main.importar_processo"))

@main_bp.route('/import_pdf', methods=['POST'])
@login_required
def import_pdf():
    """
    Função principal que inicia o fluxo de trabalho.
    Refatorada para: 1. Processar o Ofício (Referência). 2. INICIAR o Worker Thread.
    O restante do processamento (Mesclagem, OCR, Classificação e Consulta DB)
    será movido para o Worker.
    """
    global source_description
    project_id = get_current_projeto_id()
    paths = get_project_path(project_id)
    current_user_login = session.get('user_login', 'Sistema')

    logger.info(f"Iniciando 'Import PDF' (Inicialização) para o projeto {project_id} por {current_user_login}")

    # --- 1. Pré-Verificações de Entrada ---
    if not paths.pdf_input_dir.exists() or not any(paths.pdf_input_dir.glob("*.pdf")):
        logger.warning("Fluxo abortado: Pasta de PDFs vazia ou inexistente.")
        flash("Selecione primeiro a pasta contendo PDFs.", "danger")
        return redirect(url_for("main.importar_processo"))

    # 2. Garantir diretórios de trabalho (rápido)
    try:
        paths.create_dirs()
        logger.debug("Diretórios de saída preparados/limpos.")
    except Exception as e:
        logger.error(f"Erro ao criar/limpar diretórios: {e}", exc_info=True)
        flash(f"Erro ao preparar diretórios: {e}", "danger")
        return redirect(url_for("main.importar_processo"))

    # --- 3. Processamento do Ofício (Referência) - MANTIDO NA THREAD PRINCIPAL ---
    lista_ref_set = set()
    try:
        if paths.oficio_pdf_path.exists():
            lista_raw = extrair_autorizacoes_oficio(paths.oficio_pdf_path)

            if lista_raw:
                df_list = pd.DataFrame(lista_raw, columns=["indice", "data", "numero_autorizacao", "nome_pdf"])
                df_list.to_csv(paths.aut_ref_csv, index=False, encoding="utf-8-sig")

                # Popula o set de referência
                lista_ref_set = {clean_digits(x) for x in df_list["numero_autorizacao"] if len(clean_digits(x)) == 15}
                logger.info(f"Ofício processado. {len(lista_ref_set)} autorizações de referência extraídas.")
                flash(f"Ofício processado: {len(lista_ref_set)} autorizações de referência extraídas.", "success")
            else:
                logger.warning("Ofício processado mas nenhuma autorização foi extraída.")
                flash("Ofício processado mas nenhuma autorização foi extraída. O processamento continuará.", "warning")
        else:
            flash("Atenção: Arquivo de ofício não encontrado. A classificação será feita apenas pelo OCR.", "warning")

    except Exception as e:
        logger.error(f"Erro ao processar o Ofício: {e}", exc_info=True)
        flash(f"Erro CRÍTICO ao processar o Ofício: {e}", "danger")
        # Neste ponto, o processo deve ser interrompido ou continuar sem referência
        # Decidi continuar (para não travar a aplicação), mas com aviso severo.
        lista_ref_set = set()

    # --- 4. INICIAR O WORKER THREAD PARA O TRABALHO PESADO ---
    try:
        # A lista de referência é salva (se houver) e passada/acessada pelo worker,
        # mas como é pequena, o worker pode simplesmente ler paths.aut_ref_csv.

        # Chamada real ao Worker (substitua pela sua implementação de start_worker_thread)
        # O worker irá cuidar de: Mesclagem, Conversão, OCR, Classificação e Consulta ao BD.
        start_worker_thread(project_id)

        flash("Processamento do Laudo (Mesclagem, OCR, Consulta DB) iniciado em segundo plano.", "info")
        logger.info(f"Worker de processamento iniciado para o projeto {project_id}.")

        # 5. Grava o metadata (apenas o status de INÍCIO)
        update_project_metadata(
            project_path=paths.project_root,
            current_user=current_user_login,
            action="Worker de Processamento Principal Iniciado",
            status="Em Processamento"
        )

    except Exception as e:
        logger.error(f"Erro CRÍTICO ao iniciar o Worker Thread: {e}", exc_info=True)
        flash(f"Erro CRÍTICO: Falha ao iniciar o processamento em segundo plano: {e}", "danger")

        # Grava o metadata de falha
        update_project_metadata(
            project_path=paths.project_root,
            current_user=current_user_login,
            action=f"Falha ao Iniciar Worker: {e}",
            status="Falha Crítica"
        )
        return redirect(url_for("main.importar_processo"))

    # --- 5. Redireciona para uma página de status ou diretamente para a visualização ---
    # Redirecionamos para a visualização, que agora será responsável por aguardar o worker.
    # Os conjuntos de classificação não são mais passados via URL, pois a view_authorizations
    # irá ler os resultados do CSV após a conclusão do worker.
    return redirect(url_for("main.view_authorizations"))


@main_bp.route('/progress_stream')
@login_required
def progress_stream():
    """Endpoint para Server-Sent Events (SSE) para stream de progresso do PROJETO."""
    project_id = get_current_projeto_id(create_if_none=False)

    # A log_action é omitida aqui, pois o objetivo é apenas abrir o stream.

    def event_stream(pid):
        if not pid:
            yield "data: error_no_project\n\n"
            return

        # Garante que a fila exista. Pega a fila ou cria uma nova.
        if pid not in PROGRESS_QUEUES:
            PROGRESS_QUEUES[pid] = queue.Queue()

        q = PROGRESS_QUEUES[pid]
        # ********************

        try:
            while True:
                try:
                    msg = q.get(timeout=30)
                    yield f"data: {msg}\n\n"
                    if "concluído" in msg or "erro" in msg:
                        break
                except queue.Empty:
                    yield ": keep-alive\n\n"
        finally:
            # Esta limpeza no final está CORRETA.
            if pid in PROGRESS_QUEUES:
                del PROGRESS_QUEUES[pid]

    return Response(event_stream(project_id), mimetype="text/event-stream")


# -------------------- Rotas de Projeto e I/O --------------------

@main_bp.route("/load_project_zip", methods=["GET", "POST"])
@login_required
def load_project_zip():
    """
    Carrega um arquivo ZIP de projeto, criando-o com um ID temporário e
    obtendo o nome final e metadados ('metadata.json') para gerar um ID final único.
    O diretório de destino é sobrescrito se já existir.
    """
    user_id = get_safe_user_id()
    new_project_id = None
    temp_project_name = f"Temporario_Upload_{user_id}"

    # Armazena o ID temporário para uso no bloco try/except e na limpeza
    temp_project_id = None

    # Valores iniciais de fallback
    final_project_name = "Projeto Importado (Nome não lido)"
    razao_social = None
    cnpj = None
    nup_sei = None

    if request.method == "POST":

        # --- 1. Validação do Arquivo ---
        if 'project_zip' not in request.files:
            flash("Nenhum arquivo selecionado.", "error")
            return redirect(request.url)

        file = request.files['project_zip']
        if file.filename == '' or not file.filename.lower().endswith('.zip'):
            logger.warning(f"Upload de projeto falhou (não é ZIP). User ID: {user_id}")
            flash("Arquivo inválido. Envie um arquivo .zip do projeto.", "error")
            return redirect(request.url)

        try:
            # --- 2. Criação da Estrutura com ID Temporário ---
            temp_project_id = create_new_project(
                temp_project_name,
                razao_social='Temp_RS',
                cnpj='00.000.000/0000-00'
            )
            new_project_id = temp_project_id  # ID em uso é o temporário inicialmente

            paths_temp = get_project_paths(temp_project_id)
            extract_path = paths_temp.project_root

            logger.info(f"Iniciando upload de ZIP. ID Temporário: {temp_project_id}. User ID: {user_id}")
            log_action('UPLOAD_ZIP_PROJETO', 'Projeto',
                       f'Início da extração com ID temporário: {temp_project_id}. User ID: {user_id}')

            # --- 3. Extração do Arquivo ZIP ---
            # O metadata.json é extraído aqui
            with zipfile.ZipFile(file, 'r') as zip_ref:
                zip_ref.extractall(extract_path)

            # --- 4. Leitura dos Metadados do DISCO e Geração do ID/Nome Final ---
            # A função resolve_project_metadata_from_disk deve ler o metadata.json extraído
            metadata = resolve_project_metadata_from_disk(paths_temp, temp_project_name)

            # --- Adicione esta linha para debug: ---
            logger.info(f"Metadados lidos do disco: {metadata}")
            # -------------------------------------

            final_project_name = metadata.get('project_name', final_project_name)
            razao_social = metadata.get('razao_social')
            cnpj = metadata.get('cnpj')
            nup_sei = metadata.get('nup_sei')

            # 1. Trata None/String Vazia para validação
            cnpj_validado = str(cnpj).strip() if cnpj is not None else ""
            nup_sei_validado = str(nup_sei).strip() if nup_sei is not None else ""

            # 2. Validação: Checa se a string resultante está vazia OU se é literalmente 'None'
            is_cnpj_invalid = not cnpj_validado or cnpj_validado.lower() == 'none'
            is_nup_invalid = not nup_sei_validado or nup_sei_validado.lower() == 'none'

            if is_nup_invalid or is_cnpj_invalid:
                logger.error(f"Valores de metadados críticos inválidos ou nulos: CNPJ='{cnpj}', NUP='{nup_sei}'")
                raise Exception(
                    "Metadados críticos (NUPSEI ou CNPJ) não encontrados no metadata.json ou inválidos (não podem ser vazios/None).")

            # --- 4.1. Geração do ID Final ---
            nup_slug = slugify(nup_sei_validado)
            cnpj_slug = slugify(cnpj_validado)
            new_final_project_id = f"{nup_slug}_{cnpj_slug}_{str(uuid.uuid4())[:8]}"

            # Garante que o new_project_id agora reflete o ID final para a limpeza (se falhar adiante)
            new_project_id = new_final_project_id

            # --- 4.1.1. Atualiza o DB com o ID e metadados finais
            update_project_id_and_metadata(
                old_project_id=temp_project_id,
                new_project_id=new_final_project_id,
                project_name=final_project_name,
                razao_social=razao_social,
                cnpj=cnpj,
                nup_sei=nup_sei
            )

            # 4.1.2. Renomeia/SOBRESCRITA do diretório no disco
            rename_or_replace_project_directory(temp_project_id, new_final_project_id)

            # --- 5. Sucesso, Configuração e Análise de Conteúdo ---
            session['project_id'] = new_project_id
            paths = get_project_paths(new_project_id)

            project_summary = get_project_content_summary(paths)
            session['project_summary'] = project_summary

            logger.info(
                f"Projeto ZIP '{final_project_name}' carregado com sucesso. ID Final: {new_final_project_id}")
            log_action('UPLOAD_ZIP_PROJETO', 'Projeto',
                       f'Sucesso na extração. Nome: {final_project_name}. CNPJ: {cnpj}. ID: {new_final_project_id}. User ID: {user_id}')
            flash(f"Projeto '{final_project_name}' (CNPJ: {cnpj}) carregado com sucesso!",
                  "success")

            return redirect(url_for("main.index", project_id=new_final_project_id))


        except Exception as e:
            # --- 6. Limpeza em Caso de Erro ---
            log_action('ERRO_UPLOAD', 'Projeto',
                       f'Falha: {e}. Nome: {final_project_name}. ID (Temp): {temp_project_id}. User ID: {user_id}')

            logger.error(f"Erro ao carregar projeto ZIP (Limpeza de Temp ID): {e}", exc_info=True)

            if temp_project_id:
                delete_project(temp_project_id)

            session.pop('project_id', None)

            flash(f"Erro ao carregar ou extrair o projeto. (Detalhe: {e})", "error")
            traceback.print_exc()
            return redirect(request.url)

    # Rota GET
    return render_template("upload_project.html")

@main_bp.route("/save_project", methods=["GET"])
@login_required
def show_save_project_options():
    """Renderiza a página para configurar o salvamento do projeto."""
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        flash("Nenhum projeto ativo para salvar.", "error")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO', 'Download', f'Acesso negado: Sem projeto ativo para salvar. User ID: {user_id}')
        return redirect(url_for("main.index"))

    # Log de Sistema (arquivo)
    logger.info(f"Usuário {user_id} acessou opções de salvar projeto {project_id}.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('ACESSO', 'Download', f'Opções de download acessadas. Projeto ID: {project_id}. User ID: {user_id}')

    # Passa o project_id para o template
    return render_template(
        "save_project.html",
        project_id=project_id,
        default_name=f"projeto_{project_id}.zip"  # Nome sugerido para o campo
    )


@main_bp.route("/download_project", methods=["POST"])
@login_required
def download_project_zip():
    """Compacta e baixa todo o diretório do projeto como um arquivo ZIP."""
    # ... código de verificação de projeto e ID do usuário (sem alterações) ...
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        flash("Nenhum projeto ativo para baixar.", "error")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_ZIP_PROJETO', 'Projeto', f'Falha: Sem projeto ativo para download. User ID: {user_id}')
        return redirect(url_for("main.index"))

    # Pega o nome do arquivo enviado pelo formulário (ex: 'download_name')
    download_name = request.form.get("download_name", f"projeto_{project_id}.zip")
    if not download_name.endswith(".zip"):
        download_name += ".zip"

    # Log de Sistema (arquivo)
    logger.info(f"Iniciando compactação para download do projeto {project_id} como {download_name}.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('DOWNLOAD_ZIP_PROJETO', 'Projeto',
               f'Iniciando download ZIP. Nome: {download_name}. Projeto ID: {project_id}. User ID: {user_id}')
    paths = get_project_path(project_id)

    # Cria o arquivo ZIP na memória
    memory_file = io.BytesIO()

    try:
        with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
            project_root = paths.project_root
            # Percorre todos os arquivos dentro do diretório do projeto
            for root, dirs, files in os.walk(project_root):
                for file in files:
                    file_path = Path(root) / file

                    # Nome do arquivo dentro do ZIP deve ser relativo à pasta raiz do PROJETO
                    # Isso garante que o ZIP não terá a pasta do projeto como raiz.
                    archive_name = file_path.relative_to(project_root)  # <--- MUDANÇA AQUI

                    zf.write(file_path, arcname=archive_name)

        memory_file.seek(0)
        # ... código de log e envio (sem alterações) ...
        logger.info(f"Download do projeto {project_id} pronto.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_ZIP_PROJETO', 'Projeto',
                   f'Download ZIP pronto para envio. Projeto ID: {project_id}. User ID: {user_id}')

        # Esta função aciona o diálogo de download do navegador
        return send_file(
            memory_file,
            download_name=download_name,  # Usa o nome do formulário
            as_attachment=True,
            mimetype='application/zip'
        )

    except Exception as e:
        # ... código de tratamento de erro (sem alterações) ...
        logger.error(f"Erro ao compactar projeto para download: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_DOWNLOAD', 'Projeto',
                   f'Falha ao compactar projeto: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Erro ao salvar o projeto: {e}", "error")
        traceback.print_exc()
        return redirect(url_for("main.index"))


@main_bp.route("/download_imagens_zip")
@login_required
def download_imagens_zip():
    """Compacta e baixa todas as imagens processadas DO PROJETO."""

    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # Acesso seguro ao ID do usuário

    if not project_id:
        flash("Nenhum projeto ativo.", "danger")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_ZIP_IMAGENS', 'Imagens', f'Falha: Sem projeto ativo. User ID: {user_id}')
        return redirect(url_for("main.index"))

    # Log de Sistema (arquivo)
    logger.info(f"Solicitado download ZIP de imagens para o projeto {project_id}.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('DOWNLOAD_ZIP_IMAGENS', 'Imagens',
               f'Solicitado download de imagens ZIP. Projeto ID: {project_id}. User ID: {user_id}')
    paths = get_project_path(project_id)

    # 1. VERIFICAR SE O DIRETÓRIO EXISTE
    if not paths.images_dir.exists():
        # Log de Sistema (arquivo)
        logger.warning(f"Diretório de imagens não encontrado: {paths.images_dir}")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_ZIP_IMAGENS', 'Imagens',
                   f'Diretório de imagens não encontrado. Projeto ID: {project_id}. User ID: {user_id}')
        flash("Diretório de imagens não encontrado para este projeto.", "warning")
        return redirect(url_for("main.index"))

    # 2. CONTAR ARQUIVOS NO DIRETÓRIO
    # Usando Path.iterdir() para verificar se há algum arquivo (não diretório)
    # iterdir() é mais eficiente do que glob('**/*') para uma verificação de existência

    image_files = [p for p in paths.images_dir.iterdir() if p.is_file()]

    if not image_files:
        flash("Nenhuma imagem processada encontrada no projeto.", "warning")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_ZIP_IMAGENS', 'Imagens',
                   f'Nenhuma imagem processada encontrada. Projeto ID: {project_id}. User ID: {user_id}')
        return redirect(url_for("main.index"))

    # Se houver imagens, prossegue com a criação do ZIP
    memory_file = io.BytesIO()

    try:
        with zipfile.ZipFile(memory_file, 'w', zipfile.ZIP_DEFLATED) as zf:
            # A lógica de os.walk é boa para incluir subdiretórios, se houver
            for root, dirs, files in os.walk(paths.images_dir):
                for file in files:
                    file_path = Path(root) / file
                    # Garante que o arquivo zip não contenha a estrutura de pastas do sistema
                    archive_name = file_path.relative_to(paths.images_dir)
                    zf.write(file_path, arcname=archive_name)

        memory_file.seek(0)

        return send_file(
            memory_file,
            download_name=f"imagens_projeto_{project_id}.zip",
            as_attachment=True,
            mimetype='application/zip'
        )
    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao criar ZIP de imagens: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_DOWNLOAD', 'Imagens',
                   f'Falha ao criar ZIP de imagens: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash("Erro ao gerar arquivo ZIP.", "danger")
        return redirect(url_for("main.index"))


@main_bp.route("/project_files/<path:filename>")
@login_required
def serve_project_file(filename):
    """Serve imagens do diretório de imagens (images_dir)."""
    project_id = get_current_projeto_id(create_if_none=False)
    if not project_id:
        return "Projeto não encontrado.", 404

    paths = get_project_path(project_id)
    # Resolve() para garantir o caminho absoluto e evitar problemas de segurança.
    root_dir = paths.images_dir.resolve()

    try:
        # A URL final será algo como /project_files/autorizacao_seq01_p0001.jpg
        return send_from_directory(
            root_dir,
            filename,
            as_attachment=False
        )
    except FileNotFoundError:
        return "Arquivo não encontrado.", 404
    except Exception:
        return "Erro ao servir arquivo.", 500

@main_bp.route('/download_oficio_autorizacoes')
@login_required
def download_oficio_autorizacoes():
    """Serve o arquivo CSV de autorizações de referência extraídas do Ofício."""
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()

    if not project_id:
        log_action('ACESSO_NEGADO', 'Download Ofício CSV', f'Falha: Sem projeto ativo. User ID: {user_id}')
        flash("Nenhum projeto ativo para download.", "error")
        return redirect(url_for("main.index"))

    paths = get_project_path(project_id)
    # O arquivo gerado na importação é paths.aut_ref_csv
    file_path = paths.aut_ref_csv

    if not file_path.exists():
        logger.warning(f"Tentativa de download de CSV de referência do Ofício inexistente: {file_path}")
        log_action('DOWNLOAD_OFICIO_AUT_CSV', 'Download Ofício CSV', f'Falha: Arquivo de referência não encontrado. Projeto ID: {project_id}. User ID: {user_id}')
        flash("O arquivo CSV de autorizações do Ofício ainda não foi gerado ou não existe.", "danger")
        return redirect(url_for("main.index"))

    logger.info(f"Download de CSV de autorizações do Ofício solicitado para {project_id}.")
    log_action('DOWNLOAD_OFICIO_AUT_CSV', 'Download Ofício CSV', f'CSV de Referência do Ofício baixado. Projeto ID: {project_id}. User ID: {user_id}')

    try:
        return send_file(
            file_path,
            download_name=f"autorizacoes_oficio_{project_id}.csv",
            as_attachment=True,
            mimetype='text/csv'
        )
    except Exception as e:
        logger.error(f"Erro ao servir CSV de autorizações do Ofício: {e}", exc_info=True)
        log_action('ERRO_DOWNLOAD', 'Download Ofício CSV', f'Falha ao servir CSV de referência: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Erro ao baixar o arquivo: {e}", "danger")
        return redirect(url_for("main.index"))


@main_bp.route('/view_authorizations')
@login_required
def view_authorizations():
    """
    Rota que renderiza o template 'detalhes_autorizacao.html' com os dados processados,
    separando em 3 grupos: positivas, negativas e exóticas.

    Implementação: Adiciona mecanismo de espera (polling) na fila de job
    para garantir que 'paths.mappings_csv' esteja pronto antes da leitura.
    """

    # --- 1. INSTANCIAR A CLASSE ProjectPaths ---
    project_id = get_current_projeto_id(create_if_none=False)

    logger.info(f"Acessando visualização de autorizações para projeto {project_id}.")

    if not project_id:
        flash("Erro: ID do projeto não encontrado na sessão. Por favor, abra ou crie um novo projeto.", "danger")
        return redirect(url_for('main.index'))

    paths = get_project_path(project_id)
    job_queue = get_job_queue(project_id)

    # 1.1. Tentar ler o CSV de autorizações (referências) (Lógica mantida)
    try:
        auth_df = pd.read_csv(paths.aut_ref_csv)
        auth_keys = auth_df['numero_autorizacao'].tolist()
    except FileNotFoundError:
        logger.warning(f"Arquivo aut_ref_csv não encontrado: {paths.aut_ref_csv}")
        flash(
            f"Alerta: Arquivo de referências de autorização não encontrado. Por favor, importe e processe o PDF do Ofício.",
            "warning")
        return redirect(url_for('main.index'))
    except KeyError:
        logger.error("Coluna 'numero_autorizacao' não encontrada no CSV de referência.")
        flash(
            "Erro: Coluna 'numero_autorizacao' não encontrada no arquivo de referências. Verifique a estrutura do arquivo.",
            "danger")
        return redirect(url_for('main.index'))

    # 1.2. MÁQUINA DE ESPERA E SINCRONIZAÇÃO (Nova Lógica Dinâmica)
    try:
        if job_queue:
            logger.info(f"Job ativo encontrado. Aguardando sinal de conclusão do arquivo {paths.mappings_csv.name}.")

            start_time = time.time()
            file_ready = False

            while time.time() - start_time < MAX_WAIT_TIME_SECONDS:
                try:
                    # Tenta obter uma mensagem da fila (timeout=1 para não bloquear o Flask)
                    message = job_queue.get(timeout=1)

                    if message == SUCCESS_SIGNAL:
                        logger.info("Sinal de ARQUIVO_PRONTO recebido. Prosseguindo com a leitura.")
                        file_ready = True
                        break

                    if message == FAILURE_SIGNAL or message.startswith("erro:"):
                        logger.error(f"Sinal de FALHA recebido: {message}")
                        flash(f"O processamento do job falhou: {message}", 'danger')
                        return redirect(url_for('main.index'))

                    # Opcional: Aqui você pode atualizar um status na interface se necessário
                    # logger.debug(f"Status do Worker: {message}")

                except queue.Empty:
                    # Nenhuma nova mensagem, continua esperando
                    pass

            if not file_ready:
                logger.warning(
                    f"Tempo de espera esgotado ({MAX_WAIT_TIME_SECONDS}s) para o arquivo {paths.mappings_csv.name}.")
                flash(
                    "O processamento do laudo está demorando muito. Por favor, tente novamente mais tarde. Verifique os logs do worker.",
                    'warning')
                return redirect(url_for('main.index'))

        # 1.3. Tentar Obter os dados de mapeamento de imagens (Agora, esperamos que esteja pronto)
        # Se não havia job_queue ou se o sinal foi recebido, tentamos ler.
        mapped_images_df = pd.read_csv(str(paths.mappings_csv))

    except FileNotFoundError:
        # Se não há job ativo, e o arquivo não existe.
        logger.warning(f"Arquivo mappings_csv não encontrado: {paths.mappings_csv}")
        flash(
            f"Alerta: Arquivo de mapeamento de imagens não encontrado. Por favor, importe e processe o PDF do Ofício e as imagens do laudo.",
            "warning")
        return redirect(url_for('main.index'))
    except pd.errors.EmptyDataError:
        logger.error(f"EmptyDataError ao ler mappings_csv: {paths.mappings_csv}")
        flash("Erro: O arquivo de mapeamento foi encontrado, mas está vazio ou inválido. Processe o laudo novamente.",
              'danger')
        return redirect(url_for('main.index'))
    except Exception as e:
        logger.error(f"Erro inesperado ao ler mappings_csv: {str(e)}", exc_info=True)
        flash(f"Erro inesperado ao acessar o mapeamento: {str(e)}", 'danger')
        return redirect(url_for('main.index'))

    # --- 2. SEPARAR OS 3 GRUPOS DE AUTORIZAÇÕES --- (Lógica mantida)
    auths_em_pdf = set(mapped_images_df['autorizacao_final'].unique().tolist())
    auths_em_ref = set(auth_keys)

    auths_positivas_set = auths_em_pdf & auths_em_ref
    auths_negativas_set = auths_em_ref - auths_em_pdf
    auths_exoticas_set = auths_em_pdf - auths_em_ref

    # --- 3. CONSTRUIR OS TRÊS DICIONÁRIOS COM IMAGENS --- (Lógica mantida)
    dicts = {
        'auths_positivas': {},
        'auths_negativas': {},
        'auths_exoticas': {}
    }

    # Positivas: com imagens do PDF
    for auth in auths_positivas_set:
        group_df = mapped_images_df[mapped_images_df['autorizacao_final'] == auth]
        caminhos = [
            os.path.join(str(paths.images_dir), nome_imagem)
            for nome_imagem in group_df['nome_imagem']
        ]
        dicts['auths_positivas'][auth] = caminhos

    # Negativas: sem imagens (listas vazias)
    for auth in auths_negativas_set:
        dicts['auths_negativas'][auth] = []

    # Exóticas: com imagens do PDF
    for auth in auths_exoticas_set:
        group_df = mapped_images_df[mapped_images_df['autorizacao_final'] == auth]
        caminhos = [
            os.path.join(str(paths.images_dir), nome_imagem)
            for nome_imagem in group_df['nome_imagem']
        ]
        dicts['auths_exoticas'][auth] = caminhos

    # --- 4. ORDENAR CADA DICIONÁRIO --- (Lógica mantida)
    dicts['auths_positivas'] = dict(sorted(dicts['auths_positivas'].items()))
    dicts['auths_negativas'] = dict(sorted(dicts['auths_negativas'].items()))
    dicts['auths_exoticas'] = dict(sorted(dicts['auths_exoticas'].items()))

    # --- 5. CALCULAR TOTAIS PARA AS ABAS --- (Lógica mantida)
    total_positivas = len(dicts['auths_positivas'])
    total_negativas = len(dicts['auths_negativas'])
    total_exoticas = len(dicts['auths_exoticas'])

    logger.info(
        f"Autorizações - Positivas: {total_positivas}, Negativas: {total_negativas}, Exóticas: {total_exoticas}")

    # --- 6. OBTER OCORRÊNCIAS (AUTORIZAÇÕES CONCLUÍDAS) --- (Lógica mantida)
    auth_occurrences = get_authorizations_with_occurrences()

    # --- 7. RENDERIZAR O TEMPLATE --- (Lógica mantida)
    # Aqui, a variável 'autorizacoes_e_caminhos' que você estava calculando
    # nos passos 2 e 3 (depois do item 5) não está sendo usada no seu template,
    # apenas 'dicts['auths_positivas']', então mantive a estrutura do template.

    return render_template('detalhes_autorizacao.html',
                           auth_keys=auth_keys,
                           mapped_images={},  # Não mais usada, mantida por segurança/compatibilidade
                           auths_positivas=dicts['auths_positivas'],
                           auths_negativas=dicts['auths_negativas'],
                           auths_exoticas=dicts['auths_exoticas'],
                           total_positivas=total_positivas,
                           total_negativas=total_negativas,
                           total_exoticas=total_exoticas,
                           auth_occurrences=auth_occurrences
                           )


@main_bp.route('/download_ocorrencias_csv/<string:filename>')
@login_required
def download_ocorrencias_csv(filename):
    """Serve o arquivo CSV de ocorrências gerado na visualização."""
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()

    if not project_id:
        flash("Nenhum projeto ativo para download.", "error")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_OCORRENCIAS', 'Resultados', f'Falha: Sem projeto ativo para download. User ID: {user_id}')
        return redirect(url_for("main.index"))

    paths = get_project_path(project_id)
    file_path = paths.ocorrencias_csv  # Nome do arquivo é fixo (ocorrencias.csv)

    if not file_path.exists():
        # Log de Sistema (arquivo)
        logger.warning(f"Tentativa de download de CSV de ocorrências inexistente: {file_path}")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('DOWNLOAD_OCORRENCIAS', 'Resultados',
                   f'Falha: Arquivo CSV de ocorrências não encontrado. Projeto ID: {project_id}. User ID: {user_id}')
        flash("O arquivo de ocorrências ainda não foi gerado ou não existe.", "danger")
        return redirect(url_for("main.view_authorizations"))

    # Log de Sistema (arquivo)
    logger.info(f"Download de CSV de ocorrências solicitado para {project_id}.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('DOWNLOAD_OCORRENCIAS', 'Resultados',
               f'CSV de Ocorrências baixado. Projeto ID: {project_id}. User ID: {user_id}')

    try:
        return send_file(
            file_path,
            download_name=filename,
            as_attachment=True,
            mimetype='text/csv'
        )
    except Exception as e:
        # Log de Sistema (arquivo)
        logger.error(f"Erro ao servir CSV de ocorrências: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_DOWNLOAD', 'Resultados',
                   f'Falha ao servir CSV de ocorrências: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Erro ao baixar o arquivo: {e}", "danger")
        return redirect(url_for("main.view_authorizations"))


@main_bp.route('/delete/<string:project_id>', methods=['POST'])
@login_required
@admin_required
def delete_project_route(project_id):
    """Exclui permanentemente o diretório do projeto."""
    user_id = get_safe_user_id()

    try:
        # Log de Sistema (arquivo)
        logger.warning(f"USUÁRIO {user_id} SOLICITOU EXCLUSÃO DO PROJETO: {project_id}")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('INICIO_DELECAO', 'Projeto',
                   f'Solicitação de exclusão do projeto. Projeto ID: {project_id}. User ID: {user_id}')

        delete_project(project_id)

        # Log de Sistema (arquivo)
        logger.info(f"Projeto {project_id} excluído com sucesso.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('SUCESSO_DELECAO', 'Projeto',
                   f'Projeto excluído com sucesso. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Projeto '{project_id}' excluído permanentemente.", 'warning')

    except Exception as e:
        # Log de Sistema (arquivo)
        logger.critical(f"Falha ao excluir projeto {project_id}: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_DELECAO', 'Projeto',
                   f'Falha crítica ao excluir projeto: {project_id}. Erro: {e}. User ID: {user_id}')
        flash(f"Erro ao excluir projeto: {e}", "danger")

    return redirect(url_for('main.list_projects'))


@main_bp.route('/process_viewer')
@login_required
def process_viewer_route():
    """
    ROTA PRINCIPAL DE VISUALIZAÇÃO DO PROCESSO:
    Exibe a interface onde a detecção de objetos e as páginas do processo são revisadas.
    Requer que um projeto esteja ativo na sessão.
    """
    project_id = get_current_projeto_id(create_if_none=False)
    user_id = get_safe_user_id()  # CORREÇÃO: Acesso seguro ao ID do usuário

    if not project_id:
        # Log de Sistema (arquivo)
        logger.warning("Acesso ao Visualizador de Processo negado: Nenhum projeto ativo.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO_NEGADO', 'Visualizador Principal', f'Acesso negado: Sem projeto ativo. User ID: {user_id}')
        flash("Nenhum projeto ativo. Por favor, carregue um projeto primeiro.", 'warning')
        return redirect(url_for('main.list_projects'))

    paths = get_project_path(project_id)

    # Verifica se o mapeamento de imagens existe (etapa de conversão)
    if not paths.mappings_csv.exists():
        # Log de Sistema (arquivo)
        logger.warning(f"Acesso ao Visualizador de Processo negado: Mapeamento ausente no projeto {project_id}.")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO_NEGADO', 'Visualizador Principal',
                   f'Acesso negado: Mapeamento de imagens ausente. Projeto ID: {project_id}. User ID: {user_id}')
        flash("As imagens do processo não foram geradas. Execute o passo de importação primeiro.", 'warning')
        return redirect(url_for('main.index'))

    try:
        # Carrega o mapeamento para obter a lista de imagens e páginas
        df_map = pd.read_csv(str(paths.mappings_csv))
        # O nome da imagem é usado para servir o arquivo
        images_map = df_map[['nome_imagem', 'pagina_original', 'autorizacao_final']].to_dict('records')

        # Carrega a config/metadados do projeto
        project_details = get_project_details(project_id)

        # Log de Sistema (arquivo)
        logger.info(f"Visualizador de Processo aberto para projeto {project_id}. Total de páginas: {len(images_map)}")
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ACESSO', 'Visualizador Principal',
                   f'Visualizador de Processo aberto. Total de páginas: {len(images_map)}. Projeto ID: {project_id}. User ID: {user_id}')

        # O template 'process_viewer.html' usará 'images_map' para exibir as imagens
        # e a navegação.
        return render_template(
            'process_viewer.html',
            project_id=project_id,
            images_map=images_map,
            project_name=project_details.get('razao_social', 'Projeto Desconhecido'),
            total_pages=len(images_map)
        )

    except Exception as e:
        # Log de Sistema (arquivo)
        logger.critical(f"Erro ao carregar o Visualizador de Processo para {project_id}: {e}", exc_info=True)
        # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
        log_action('ERRO_ACESSO', 'Visualizador Principal',
                   f'Erro ao carregar o Visualizador: {e}. Projeto ID: {project_id}. User ID: {user_id}')
        flash(f"Erro crítico ao carregar o visualizador: {e}", 'danger')
        return redirect(url_for('main.index'))


# Rota que não estava presente, mas deve ser mantida para navegação:
@main_bp.route('/logout')
@login_required
def logout():
    """Rota para logout do usuário."""
    # A log_action é omitida aqui, pois a função `log_action` do utils.py
    # já pode estar lidando com o log de logout internamente no módulo de autenticação
    # ou de forma automática ao destruir a sessão de login (logout_user).
    from flask_login import logout_user
    user_id = get_safe_user_id()
    logout_user()

    # Log de Sistema (arquivo)
    logger.info(f"Usuário {user_id} deslogado com sucesso.")
    # Log de Auditoria (DB) - CORREÇÃO (4 argumentos para 3)
    log_action('LOGOUT', 'Autenticação', f'Usuário deslogado. User ID: {user_id}')

    flash("Você foi desconectado.", 'info')
    return redirect(url_for('auth.login'))

@main_bp.route('/projeto/<project_name>')
def show_project(project_name):
    """
    Rota dinâmica para exibir os detalhes de um projeto específico.
    (Permanece com o nome 'show_project')
    """
    project = get_project_details(project_name)

    if project is None:
        abort(404)

    return render_template('detalhe_projeto.html', project=project)

@main_bp.route('/imagem')
@login_required
def servir_imagem():
    path_str = request.args.get('path')

    if not path_str:
        abort(400)

    # Obtém o project_id da sessão
    project_id = get_current_projeto_id(create_if_none=False)
    if not project_id:
        abort(403)

    # Base segura → diretório real de imagens do projeto
    paths = get_project_path(project_id)
    base_dir = Path(paths.images_dir).resolve()

    # Normaliza o caminho recebido
    requested_path = Path(path_str).resolve()

    # Bloqueia tentativa de sair da pasta base
    if not str(requested_path).startswith(str(base_dir)):
        logger.warning(f"Tentativa de acesso não autorizado a arquivo: {path_str}")
        abort(403)

    # Confirma existência do arquivo
    if not requested_path.exists() or not requested_path.is_file():
        logger.warning(f"Arquivo de imagem solicitado não encontrado: {requested_path}")
        abort(404)

    return send_file(str(requested_path))

@main_bp.route('/visualizar_autorizacao_iframe/<int:nu_autorizacao>')
@login_required
def visualizar_autorizacao_iframe(nu_autorizacao):
    """
    Rota que renderiza o template de detalhes para ser usado como iframe.
    Lê os dados detalhados da autorização a partir do CSV do projeto
    e prepara os dados.
    """
    # 1. Obter paths do projeto e caminho do CSV
    project_id = get_current_projeto_id(create_if_none=False)
    # ... (omissão do código de paths e verificação de existência do CSV)

    paths = get_project_path(project_id)
    output_filename = "dados_autorizacoes_detalhados.csv"
    csv_path = paths.images_dir / output_filename

    if not csv_path.exists():
        return f"Dados de autorização não encontrados. Execute a consulta ao banco para gerar o arquivo: {csv_path}", 404

    try:
        # 2. Ler o DataFrame a partir do CSV
        all_cols = [
            "Num. Autorização", "Indica-estorno", "Data/Hora", "Cupom Fiscal", "CPF",
            "Nome do Paciente", "Sexo", "Data de Nascimento", "Idade no Atendimento",
            "Data Óbito", "St Óbito", "CRM", "UF CRM", "Nome Médico", "Data da Prescrição",
            "Código Barra", "Princípio Ativo", "Medicamento", "Tipo Medicamento",
            "Qtd Solicitada", "Qtd Autorizada", "Valor Pago pelo MS"
        ]

        df = pd.read_csv(csv_path, usecols=all_cols)

    except FileNotFoundError:
        return f"Erro: Arquivo CSV não encontrado em: {csv_path}", 500
    except Exception as e:
        logger.error(f"Erro ao ler CSV de autorização iframe: {e}", exc_info=True)
        return f"Erro ao carregar ou processar o CSV de autorização: {e}", 500

    # 2.1. ✨ CORREÇÃO E FORMATAÇÃO DAS COLUNAS DE DATA PARA DD/MM/AAAA

    # 🚨 TRATAMENTO ESPECÍFICO DA DATA DE NASCIMENTO (Formato AAAA-MM-DD)
    # Forçando o formato AAAA-MM-DD com format='%Y-%m-%d' para garantir a leitura correta.
    df["Data de Nascimento"] = pd.to_datetime(
        df["Data de Nascimento"],
        format='%Y-%m-%d',
        errors='coerce'  # Converte falhas de leitura (ex: texto) para NaT
    )
    # Formatação final para exibição: dd/mm/aaaa
    df["Data de Nascimento"] = df["Data de Nascimento"].dt.strftime('%d/%m/%Y').fillna('')

    # --- Outras Colunas de Data (tratamento genérico Day-First mantido) ---
    date_cols = ["Data Óbito", "Data da Prescrição"]

    # Processa colunas que são apenas datas (assumindo Day-First, ou seja, dd/mm/aaaa)
    for col in date_cols:
        df[col] = pd.to_datetime(df[col], errors='coerce', dayfirst=True)
        df[col] = df[col].dt.strftime('%d/%m/%Y').fillna('')

    # Processa a coluna Data/Hora
    date_time_col = "Data/Hora"
    df[date_time_col] = pd.to_datetime(df[date_time_col], errors='coerce', dayfirst=True)
    df[date_time_col] = df[date_time_col].dt.strftime('%d/%m/%Y %H:%M:%S').fillna('')

    # 3. Filtrar os dados pela autorização
    df_auth = df[df["Num. Autorização"] == nu_autorizacao].copy()

    if df_auth.empty:
        logger.warning(f"Autorização {nu_autorizacao} solicitada no iframe mas não encontrada no CSV.")
        return render_template('detalhe_autorizacao_iframe.html', error=f"Autorização {nu_autorizacao} não encontrada.")

    # 3.1. CRIAÇÃO DA COLUNA "CRM Completo"
    df_auth['CRM'] = df_auth['CRM'].astype(str)
    df_auth['CRM Completo'] = df_auth['CRM'] + ' - ' + df_auth['UF CRM']

    # 4. Separar dados fixos e dados detalhados
    fixed_cols = [
        "Num. Autorização", "Indica-estorno", "Data/Hora", "Cupom Fiscal", "CPF",
        "Nome do Paciente", "Sexo", "Data de Nascimento", "Idade no Atendimento",
        "Data Óbito", "St Óbito", "CRM Completo", "Nome Médico", "Data da Prescrição"
    ]
    dados_fixos = df_auth.iloc[0][fixed_cols].to_dict()

    # Colunas com dados detalhados (linha a linha)
    detail_cols = [
        "Código Barra", "Princípio Ativo", "Medicamento", "Tipo Medicamento",
        "Qtd Solicitada", "Qtd Autorizada", "Valor Pago pelo MS"
    ]

    # noinspection PyArgumentList
    dados_detalhados = df_auth[detail_cols].to_dict("records")

    # 5. Calcular o Valor Total da Autorização
    valor_total = df_auth["Valor Pago pelo MS"].sum()

    # Adicionar o campo calculado aos dados fixos para exibição
    # Formatação complexa para R$ BRL
    dados_fixos['Valor pago pelo MS'] = f"R$ {valor_total:,.2f}".replace(",", "X").replace(".", ",").replace(
        "X", ".")

    return render_template(
        'detalhe_autorizacao_iframe.html',
        dados_fixos=dados_fixos,
        dados_detalhados=dados_detalhados,
        nu_autorizacao=nu_autorizacao
    )


@main_bp.route('/ocorrencias_autorizacao_iframe/<int:nu_autorizacao>', methods=['GET', 'POST'])
@login_required
def ocorrencias_autorizacao_iframe(nu_autorizacao):
    """
    Rota que gerencia a visualização (GET) e o salvamento (POST) das ocorrências
    de uma autorização específica, incluindo a lógica de pré-preenchimento.
    """
    ocorrencias_csv_path = get_ocorrencias_csv_path()

    # --- 1. CARREGAMENTO E PRÉ-PROCESSAMENTO DO DATAFRAME PRINCIPAL (df) ---
    project_id = get_current_projeto_id(create_if_none=False)
    paths = get_project_path(project_id)
    csv_path = paths.images_dir / "dados_autorizacoes_detalhados.csv"

    if not csv_path.exists():
        return f"Dados de autorização não encontrados: {csv_path}", 404

    try:
        fixed_and_value_cols = [
            "Num. Autorização", "Indica-estorno", "Data/Hora", "Cupom Fiscal", "CPF",
            "Nome do Paciente", "Sexo", "Data de Nascimento", "Idade no Atendimento",
            "Data Óbito", "St Óbito", "CRM", "UF CRM", "Nome Médico", "Data da Prescrição",
            "Valor Pago pelo MS"
        ]
        df = pd.read_csv(csv_path, usecols=fixed_and_value_cols)

    except Exception as e:
        logger.error(f"Erro ao carregar CSV principal para ocorrências: {e}", exc_info=True)
        return f"Erro ao carregar ou processar o CSV principal: {e}", 500

    # 1.1. Processamento de Datas e Colunas Derivadas (Simplificado)
    df["Data de Nascimento"] = pd.to_datetime(df["Data de Nascimento"], format='%Y-%m-%d', errors='coerce').dt.strftime(
        '%d/%m/%Y').fillna('')
    date_cols = ["Data Óbito", "Data da Prescrição"]
    for col in date_cols:
        df[col] = pd.to_datetime(df[col], errors='coerce', dayfirst=True).dt.strftime('%d/%m/%Y').fillna('')

    df["Data"] = pd.to_datetime(df["Data/Hora"], errors='coerce', dayfirst=True).dt.strftime('%d/%m/%Y')
    df["Data/Hora"] = pd.to_datetime(df["Data/Hora"], errors='coerce', dayfirst=True).dt.strftime(
        '%d/%m/%Y %H:%M:%S').fillna('')

    # 1.2. Filtrar e Preparar dados da Autorização ATUAL
    df_auth = df[df["Num. Autorização"] == nu_autorizacao].copy()

    if df_auth.empty:
        logger.warning(f"Tentativa de gerenciar ocorrências para autorização {nu_autorizacao} não encontrada.")
        return render_template('ocorrencias_autorizacao_iframe.html',
                               error=f"Autorização {nu_autorizacao} não encontrada no ofício.")

    df_auth['CRM'] = df_auth['CRM'].astype(str)
    df_auth['CRM Completo'] = df_auth['CRM'] + ' - ' + df_auth['UF CRM']

    # 1.3. Calcular Valor Total e Dados Fixos para o Contexto
    fixed_cols = [
        "Num. Autorização", "Indica-estorno", "Data/Hora", "Cupom Fiscal", "CPF",
        "Nome do Paciente", "Sexo", "Data de Nascimento", "Idade no Atendimento",
        "Data Óbito", "St Óbito", "CRM Completo", "Nome Médico", "Data da Prescrição"
    ]
    dados_fixos = df_auth.iloc[0][fixed_cols].to_dict()
    valor_total_float = df_auth["Valor Pago pelo MS"].sum()
    valor_total_formatado = f"R$ {valor_total_float:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    dados_fixos['Valor Total da Autorização'] = valor_total_formatado

    # --- 2. LÓGICA DE SALVAMENTO (POST) ---
    if request.method == 'POST':
        logger.info(f"Recebido POST para salvar ocorrência. Auth: {nu_autorizacao}")

        # 2.1. e 2.2. Carregar e Definir Estrutura (Mantidos)
        data_autorizacao = df_auth.iloc[0]['Data']
        num_autorizacao_formatado = formatar_num_autorizacao(nu_autorizacao)
        valor_pago_formatado = formatar_valor_moeda(valor_total_float)

        colunas_ocorrencias = [
            'Data',
            'Num. Autorização',
            'Ocorrências',
            'Valor pago pelo MS'
        ]

        # 2.2. Carregar CSV de Ocorrências (df_ocorrencias)
        try:
            if ocorrencias_csv_path.exists():
                df_ocorrencias = pd.read_csv(ocorrencias_csv_path)
                # Garante que as colunas estejam na ordem correta, se o arquivo existir
                df_ocorrencias = df_ocorrencias.reindex(columns=colunas_ocorrencias)
            else:
                df_ocorrencias = pd.DataFrame(columns=colunas_ocorrencias)
        except Exception as e:
            logger.error(f"Erro ao manipular CSV de ocorrências: {e}", exc_info=True)
            return f"Erro ao manipular o arquivo de ocorrências CSV: {e}", 500

        # 2.3. Preparar a Nova Ocorrência
        ocorrencias_raw = request.form.get('ocorrencias_selecionadas_final', '').strip()

        if ocorrencias_raw:
            # O separador '|||' é definido no JavaScript
            ocorrencias_finais = ocorrencias_raw.split('|||')
        else:
            ocorrencias_finais = []

        # Salva as ocorrências como string separada por ' ; '
        ocorrencias_str = ' ; '.join(ocorrencias_finais)

        # 2.4. BUSCAR e ATUALIZAR ou PREPARAR NOVA LINHA (Refatorado)

        # Normaliza a coluna para busca: remove pontos para comparar com nu_autorizacao bruto
        # É importante fazer isso de forma segura para evitar SettingWithCopyWarning no futuro,
        # embora neste ponto a coluna de normalização seja temporária.
        df_ocorrencias['Num. Autorização Norm'] = df_ocorrencias['Num. Autorização'].astype(str).str.replace('.', '')

        # Encontra o índice da linha que corresponde à autorização atual
        # Note: nu_autorizacao é o número BRUTO (sem formatação, do formulário ou contexto)
        idx_existente = df_ocorrencias[df_ocorrencias['Num. Autorização Norm'] == str(nu_autorizacao)].index

        # Remove a coluna auxiliar imediatamente
        df_ocorrencias = df_ocorrencias.drop(columns=['Num. Autorização Norm'])

        if not idx_existente.empty:
            # --- Atualizar Linha Existente ---
            # Se encontrou um ou mais índices (deve ser apenas 1, se 'Num. Autorização' for chave),
            # atualiza o primeiro (iloc[0]) ou todos se for o caso de duplicidade
            linha_para_atualizar = idx_existente[0]

            # Atualiza os valores na linha existente
            df_ocorrencias.loc[linha_para_atualizar, 'Data'] = data_autorizacao
            df_ocorrencias.loc[linha_para_atualizar, 'Ocorrências'] = ocorrencias_str
            df_ocorrencias.loc[linha_para_atualizar, 'Valor pago pelo MS'] = valor_pago_formatado
            # O campo 'Num. Autorização' formatado deve ser mantido, mas reescrito se a formatação mudou
            df_ocorrencias.loc[linha_para_atualizar, 'Num. Autorização'] = num_autorizacao_formatado

            # df_final é o próprio df_ocorrencias após a atualização
            df_final = df_ocorrencias
            logger.info(f"Autorização {nu_autorizacao} atualizada.")

        else:
            # --- Criar Nova Linha ---
            # Não encontrou, cria a nova linha e a prepara para concatenação
            nova_linha = {
                'Data': data_autorizacao,
                'Num. Autorização': num_autorizacao_formatado,
                'Ocorrências': ocorrencias_str,
                'Valor pago pelo MS': valor_pago_formatado
            }
            df_nova_linha = pd.DataFrame([nova_linha], columns=colunas_ocorrencias)

            # 2.5. Concatenação Final (Nova linha + Existentes)
            df_final = pd.concat([
                df_nova_linha,
                df_ocorrencias  # Agora contém todas as linhas existentes
            ], ignore_index=True)
            logger.info(f"Nova ocorrência criada para {nu_autorizacao}.")

        # 2.6. Salvamento (Mantido)
        try:
            df_final.to_csv(ocorrencias_csv_path, index=False)
            logger.info(f"Arquivo CSV de ocorrências salvo com sucesso.")
        except Exception as e:
            logger.error(f"Erro ao salvar arquivo CSV de ocorrências: {e}", exc_info=True)
            return f"Erro ao salvar o arquivo de ocorrências CSV: {e}", 500

        # Retorno de sucesso (Mantido)
        return f"""
                <script>
                    alert("Ocorrências salvas com sucesso!");
                    window.parent.postMessage('ocorrenciaSalva:{nu_autorizacao}', '*'); 
                </script>
                <p>Ocorrências da Autorização {nu_autorizacao} salvas!</p>
            """

    # --- 3. LÓGICA DE EXIBIÇÃO (GET) ---
    else:
        # 3.1. Carregar as ocorrências já salvas no CSV (se houver)
        ocorrencias_salvas = []
        try:
            if ocorrencias_csv_path.exists():
                df_ocorrencias = pd.read_csv(str(ocorrencias_csv_path))
                # Normaliza para comparação: remove pontos do CSV para comparar com nu_autorizacao bruto
                df_ocorrencias['Num. Autorização Norm'] = df_ocorrencias['Num. Autorização'].astype(str).str.replace('.', '')
                auth_row = df_ocorrencias[df_ocorrencias['Num. Autorização Norm'] == str(nu_autorizacao)]
                if not auth_row.empty:
                    ocorrencias_str = auth_row.iloc[0]['Ocorrências']
                    # Separa as ocorrências pelo separador ' ; '
                    if isinstance(ocorrencias_str, str) and ocorrencias_str.strip():
                        ocorrencias_salvas = [o.strip() for o in ocorrencias_str.split(' ; ') if o.strip()]
        except Exception as e:
            logger.warning(f"Erro ao carregar ocorrências salvas para {nu_autorizacao}: {e}")
        
        # 🚨 CORREÇÃO: Certifique-se de que OPCOES_OCORRENCIAS está definida/importada
        return render_template(
            'ocorrencias_autorizacao_iframe.html',
            nu_autorizacao=nu_autorizacao,
            opcoes_ocorrencias=OPCOES_OCORRENCIAS,
            dados_fixos=dados_fixos,
            ocorrencias_salvas=ocorrencias_salvas
        )


@main_bp.route('/relatorios/planilha_ocorrencias')
@login_required
def gerar_planilha_ocorrencias():
    """
    Gera e serve o arquivo Excel com as autorizações/ocorrências.
    Permite nomear o arquivo de download via query parameter 'nome_arquivo'.
    """
    try:
        # 1. Obter dados (filtrando por pendências/ocorrências)
        dados = carregar_dados_autorizacoes()

        if not dados:
            flash('Não há autorizações com ocorrências/pendências para gerar a planilha.', 'info')
            return redirect(url_for('main.index'))

        # 2. Chamar a função utilitária para gerar o arquivo em memória
        excel_output_buffer = gerar_planilha_excel(dados)

        # 3. Preparar o nome do arquivo para download
        now = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')

        # --- NOVIDADE: TRATAMENTO DO NOME DO ARQUIVO ---

        # A. Captura o nome de arquivo opcional da query string
        # NOTA: Se o input HTML for vazio, request.args.get() retornará uma string vazia.
        nome_base_personalizado = request.args.get('nome_arquivo', '').strip()  # Padrão vazio para checagem

        # B. Limpeza e sanitização do nome do arquivo
        nome_sanitizado = re.sub(r'[^\w\s-]', '', nome_base_personalizado).strip()

        # C. Verifica se após a sanitização e remoção de espaços ele ficou vazio
        if not nome_sanitizado:
            # Se estiver vazio, define um nome padrão robusto
            nome_final = 'Planilha_Ocorrencias_Geral'
        else:
            # Substitui espaços por sublinhados
            nome_final = nome_sanitizado.replace(' ', '_')

        # D. Monta o nome final no formato Nome_Fornecido_DATA_HORA.xlsx
        now = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"{nome_final}_{now}.xlsx"

        # --- FIM DO NOVO TRATAMENTO ---

        # 4. Enviar o arquivo para o usuário
        return send_file(
            excel_output_buffer,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename
        )

    except Exception as e:
        logger.error(f"Erro ao gerar planilha de ocorrências: {e}")
        flash('Erro ao processar a geração da planilha. Verifique o log do servidor.', 'danger')
        return redirect(url_for('main.index'))


@main_bp.route('/relatorios/oficio_esclarecimento', methods=['GET'])
@login_required
def gerar_oficio_esclarecimento():
    """
    Renderiza o template HTML do Ofício de Solicitação de Esclarecimentos.
    O retorno é o HTML preenchido com os dados.
    """
    try:
        # 1. Obter metadados do projeto e dados da empresa
        project_id = get_current_projeto_id(create_if_none=False)
        paths = ProjectPaths(project_id)
        metadata_path = PROJECTS_ROOT_DIR / project_id / "metadata.json"

        # Converte para string se a função load_metadata exigir
        metadata = load_metadata(str(metadata_path))
        cnpj = metadata['cnpj']

        # Buscar dados completos da empresa.
        # ATENÇÃO: Os dados do ofício anterior, SEI e NUP *devem* estar aqui.
        dados_empresa = buscar_dados_empresa(cnpj)

        # 2. Carregar os dados das pendências (Autorizações)
        dados_autorizacoes = carregar_dados_autorizacoes()

        if not dados_autorizacoes:
            flash('Não há pendências a serem incluídas no Ofício de Esclarecimento.', 'info')
            return redirect(url_for('main.index'))

        # Gerar dados ofício
        dados_oficio = extrair_dados_oficio_do_pdf(oficio_path_or_dir=paths.oficio_pdf_path)

        # 3. Renderizar o template com os dados corretos
        # Nota: O HTML foi ajustado para usar 'dados_empresa' e 'dados_autorizacoes'
        return render_template(
            'oficio_esclarecimentos.html',
            # Passando dados da empresa, incluindo os campos extras para o corpo do ofício
            dados_empresa=dados_empresa,
            # Passando a lista de autorizações/pendências para o loop da tabela
            dados_autorizacoes=dados_autorizacoes,
            dados_oficio=dados_oficio[0]
        )

    except Exception as e:
        logger.error(f"Erro ao renderizar ofício de esclarecimento: {e}")
        flash('Erro ao processar a geração do Ofício. Verifique o log do servidor.', 'danger')
        # Redireciona para uma página de erro ou index
        return redirect(url_for('main.index'))
