import os
import logging
from logging.handlers import RotatingFileHandler
from flask import Flask
from pathlib import Path
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

# Importa as instâncias das extensões (db, login_manager) de seu módulo dedicado
from extensions import db, login_manager
# Importa de outros módulos que NÃO DEPENDEM de db/login_manager
from config import PROJECTS_ROOT_DIR
from utils import SQLAlchemyHandler

load_dotenv()

def create_app():
    """Cria, configura a instância do Flask e registra componentes."""

    app = Flask(__name__)

    # -----------------------------------------------------------------
    # 1. Configurações
    # -----------------------------------------------------------------
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'chave_secreta_padrao_muito_forte_e_longa_aqui')
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///users.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    # -----------------------------------------------------------------
    # 2. Inicialização de Extensões
    # -----------------------------------------------------------------
    db.init_app(app)
    login_manager.init_app(app)

    # Configuração do Login Manager (Lazy Import para evitar ciclo)
    with app.app_context():
        from modelos.user_model import load_user
        login_manager.user_loader(load_user)
        login_manager.login_view = 'auth.login'
        login_manager.login_message_category = 'info'

    # -----------------------------------------------------------------
    # 3. Configuração de Logs (Arquivo + Banco de Dados)
    # -----------------------------------------------------------------
    configure_logging(app)

    # -----------------------------------------------------------------
    # 4. Registro de Blueprints
    # -----------------------------------------------------------------
    register_blueprints(app)

    # -----------------------------------------------------------------
    # 5. Inicialização do Banco de Dados (Tabelas e Seed Inicial)
    # -----------------------------------------------------------------
    with app.app_context():
        init_db_data(app)

    return app


def configure_logging(app):
    """Configura handlers de log para Arquivo e Banco de Dados."""

    # Cria diretório de logs se não existir
    if not os.path.exists('logs'):
        os.mkdir('logs')

    # Formatador padrão
    formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(module)s: %(message)s')

    # --- Handler 1: Arquivo Rotativo (existente) ---
    file_handler = RotatingFileHandler(
        'logs/interface_processo.log',
        maxBytes=10240 * 1024,
        backupCount=10,
        encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    app.logger.addHandler(file_handler)

    # --- Handler 2: Banco de Dados (NOVO) ---
    # Só ativa se não estiver em modo debug/teste para evitar spam no desenvolvimento local
    if not app.debug or os.environ.get('ENABLE_DB_LOGGING') == 'True':
        try:
            db_handler = SQLAlchemyHandler()
            db_handler.setLevel(logging.INFO)  # Captura tudo de INFO para cima
            # O SQLAlchemyHandler usa o próprio formatador interno ou o padrão do record
            app.logger.addHandler(db_handler)

            # Opcional: Capturar logs internos do Werkzeug (acessos HTTP) no banco
            logging.getLogger('werkzeug').addHandler(db_handler)

        except Exception as e:
            print(f"Aviso: Não foi possível iniciar o Logging de Banco de Dados: {e}")

    app.logger.setLevel(logging.INFO)
    app.logger.info('Interface Processo - Inicialização Completa')


def register_blueprints(app):
    """Importa e registra os Blueprints."""
    # Importações aqui dentro para evitar Ciclos de Importação
    from routes.main_routes import main_bp
    from routes.auth_routes import auth_bp
    from routes.admin_routes import admin_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(admin_bp)


def init_db_data(app):
    """Cria tabelas e insere dados iniciais (Roles e Admin)."""
    from modelos.user_model import User, Role  # Importação local

    try:
        db.create_all()

        # 1. Criar Roles se não existirem
        if Role.query.filter_by(name='padrao').first() is None:
            roles = [Role(name='padrao'), Role(name='administrador')]
            db.session.add_all(roles)
            db.session.commit()
            app.logger.info("Roles iniciais criadas.")

        # 2. Criar Admin Inicial se não existir
        admin_email = 'user@saude.gov.br'
        admin_role = Role.query.filter_by(name='administrador').first()

        if admin_role and User.query.filter_by(email=admin_email).first() is None:
            admin = User(
                email=admin_email,
                password_hash=generate_password_hash('SenhaSuperSecreta2025!'),
                role=admin_role,
                nome_completo='Admin Inicial do Sistema'
            )
            db.session.add(admin)
            db.session.commit()
            app.logger.info(f"Usuário Administrador inicial criado: {admin_email}")
            print(f"Usuário Administrador inicial criado com sucesso: {admin_email}")

    except Exception as e:
        app.logger.error(f"Erro ao inicializar dados do banco: {e}")
        db.session.rollback()


# -------------------- Execução Principal --------------------
# 1. Cria a instância da aplicação
app = create_app()

if __name__ == "__main__":
    PROJECTS_ROOT_DIR.mkdir(exist_ok=True)
    app.run(debug=True, port=5000, host="0.0.0.0")