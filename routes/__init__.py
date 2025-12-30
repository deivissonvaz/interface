from flask import Blueprint
# Cria um Blueprint para as rotas
main_bp = Blueprint('main', __name__)

# Importa as rotas após a criação do blueprint
from . import main_routes