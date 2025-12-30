from flask import Blueprint, render_template, request
from flask_login import login_required
from modelos.log import LogEntry
from modelos.user_model import User
from formularios import LogFilterForm  # Importar o novo formulário
from routes.auth_routes import admin_required  # Importar o decorador admin_required
from extensions import db

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@admin_bp.route('/logs', methods=['GET'])
@login_required
@admin_required  # Restringe o acesso apenas a administradores
def view_logs():
    # 1. Inicializa o formulário de filtro
    form = LogFilterForm(request.args, meta={'csrf': False})

    # 2. Busca ações únicas no DB para preencher o SelectField
    # Adicionamos uma opção vazia para "Todos"
    unique_actions = [
        row[0]
        for row in db.session.query(LogEntry.action)
        .distinct()
        .order_by(LogEntry.action)
        .all()
    ]
    form.action_type.choices = [('', 'Todos')] + [(a, a) for a in unique_actions]

    # 3. Inicia a query base (com join para acessar o email do usuário)
    # Ordena pelo mais recente
    query = LogEntry.query.outerjoin(LogEntry.user).order_by(LogEntry.timestamp.desc())

    # 4. Aplica Filtros

    # Filtro por Tipo de Ação (action)
    if form.action_type.data:
        # Garante que o filtro só será aplicado se o valor não for a string vazia 'Todos'
        query = query.filter(LogEntry.action == form.action_type.data)

    # Filtro por E-mail do Usuário (user_email)
    if form.user_email.data:
        # Usa ilike para busca parcial case-insensitive
        query = query.filter(LogEntry.user.has(email=form.user_email.data))

    # 5. Paginação
    page = request.args.get('page', 1, type=int)
    per_page = 20
    logs = query.paginate(page=page, per_page=per_page, error_out=False)

    return render_template('view_logs.html', logs=logs, form=form)