from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import current_user, login_user, logout_user, login_required
# IMPORTANTE: Use a instância `db` do módulo de extensões que já existe
from extensions import db
from modelos.user_model import User, Role
from formularios import LoginForm, RegistrationForm, ChangePasswordForm
from functools import wraps
import logging
from utils import log_action


# Use o logger padrão para evitar dependência de 'app.logger'
logger = logging.getLogger(__name__)

auth_bp = Blueprint('auth', __name__)


# Função de Decorador para exigir perfil de Admin (RBAC)
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash('Acesso não autorizado. Apenas administradores.', 'danger')
            app.logger.warning(
                f'Tentativa de acesso não autorizado (Admin) por {current_user.email if current_user.is_authenticated else "Usuário Deslogado"}')
            return redirect(url_for('main.index'))  # Redireciona para a home ou outra página
        return f(*args, **kwargs)

    return decorated_function

# Rota de Login
@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = LoginForm()

    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()

        if user is None or not user.verify_password(form.password.data):
            flash('Credenciais inválidas. Verifique seu email e senha.', 'danger')

            # Log de Sistema (arquivo)
            logger.info(f'Tentativa de login falhou para o email: {form.email.data}')
            # Log de Auditoria (DB)
            log_action('LOGIN_FALHA', resource='Autenticação', details=f'Email: {form.email.data}, IP: {request.remote_addr}')

            return redirect(url_for('auth.login'))

        login_user(user, remember=form.remember_me.data)

        # Log de Sistema (arquivo)
        logger.info(f'Usuário logado com sucesso: {user.email}')
        # Log de Auditoria (DB)
        log_action('LOGIN_SUCESSO', resource='Autenticação', details=f'Email: {user.email}, IP: {request.remote_addr}')

        next_page = request.args.get('next')
        return redirect(next_page or url_for('main.index'))

    return render_template('login.html', form=form)


# Rota de Logout
@auth_bp.route('/logout')
@login_required
def logout():
    # Log de Auditoria (DB) - Deve ser feito ANTES do logout_user()
    log_action('LOGOUT', resource='Autenticação', details=f'Email: {current_user.email}')

    # Log de Sistema (arquivo)
    logger.info(f'Usuário deslogado: {current_user.email}')

    logout_user()
    flash('Você foi desconectado.', 'info')

    return redirect(url_for('main.index'))


# Rota de Gerenciamento de Usuários (Admin apenas)
@auth_bp.route('/admin/users', methods=['GET', 'POST'])
@login_required
@admin_required  # USANDO O DECORADOR RBAC!
def manage_users():
    # Assumindo que RegistrationForm, User e Role estão importados
    form = RegistrationForm()
    # Adicionando ordenação por nome para exibição mais limpa
    form.role_id.choices = [(r.id, r.name.capitalize()) for r in Role.query.order_by(Role.name).all()]

    if form.validate_on_submit():
        if User.query.filter_by(email=form.email.data).first():
            flash('O email já está em uso.', 'danger')
            return redirect(url_for('auth.manage_users'))

        user = User(
            email=form.email.data,
            password=form.password.data,  # O setter cuida do hash
            role_id=form.role_id.data,
            nome_completo=form.nome_completo.data
        )
        db.session.add(user)
        db.session.commit()

        flash(f'Usuário {user.email} criado com sucesso!', 'success')

        # --- CORREÇÃO DO LOGGER ---
        logger.info(f'Novo usuário criado por Admin {current_user.email}: {user.email} ({user.role.name})')

        return redirect(url_for('auth.manage_users'))

    # Incluindo relacionamento na query para otimizar o carregamento dos nomes de perfil (Role)
    users = User.query.join(Role).order_by(Role.name, User.email).all()

    return render_template('manage_users.html', reg_form=form, users=users)


# Rota para deletar usuário (Admin apenas)
@auth_bp.route('/admin/users/delete/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def delete_user(user_id):
    user = User.query.get_or_404(user_id)

    if user.id == current_user.id:
        flash('Você não pode deletar a si mesmo.', 'danger')

    # ⚠️ REVISÃO DA LÓGICA DE ADMIN (Garantindo que Role seja consultado corretamente)
    # Primeiro, encontre o objeto Role de 'administrador'
    admin_role = Role.query.filter_by(name='administrador').first()

    if admin_role and user.role_id == admin_role.id and User.query.filter_by(role_id=admin_role.id).count() <= 1:
        flash('Não é possível deletar o último administrador.', 'danger')
    else:
        # --- CORREÇÃO DO LOGGER ---
        logger.warning(f'Usuário deletado por Admin {current_user.email}: {user.email}')

        db.session.delete(user)
        db.session.commit()
        flash(f'Usuário {user.email} deletado.', 'success')

    return redirect(url_for('auth.manage_users'))


@auth_bp.route('/mudar-senha', methods=['GET', 'POST'])
@login_required
def change_password():
    form = ChangePasswordForm()

    if form.validate_on_submit():
        user = current_user  # O usuário logado

        # 1. Verifica se a senha atual está correta
        if not user.verify_password(form.current_password.data):
            flash('A senha atual fornecida está incorreta.', 'danger')
            return redirect(url_for('auth.change_password'))

        # 2. Atualiza a senha
        user.set_password(form.new_password.data)
        db.session.commit()

        logger.info(f'Senha alterada com sucesso para o usuário: {current_user.email}')
        flash('Sua senha foi alterada com sucesso!', 'success')
        return redirect(url_for('main.index'))

    return render_template('change_password.html', form=form, title='Alterar Senha')