from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

# Instâncias globais que serão inicializadas posteriormente
db = SQLAlchemy()
login_manager = LoginManager()