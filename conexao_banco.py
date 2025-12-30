# functions.py
import oracledb
import os
from dotenv import load_dotenv

# Carregar variáveis do .env primeiro
load_dotenv()

# Inicializa Oracle Instant Client em modo Thick (se configurado)
lib_dir = os.getenv("ORACLE_CLIENT_LIB")  # Ex.: C:\oracle\instantclient_21_13
if lib_dir:
    try:
        oracledb.init_oracle_client(lib_dir=lib_dir)
        print("✅ Oracle Client inicializado em modo Thick")
    except oracledb.ProgrammingError as e:
        print("⚠️ Não foi possível inicializar modo Thick, usando Thin:", e)
else:
    print("ℹ️ Variável ORACLE_CLIENT_LIB não definida, rodando em modo Thin")

def criar_conexao(usuario: str = None, senha: str = None, dsn: str = None):
    """
    Cria conexão com o banco Oracle usando python-oracledb.
    - Usuário, senha e dsn podem vir por parâmetro ou do .env
    - Variáveis esperadas no .env: ORACLE_USER, ORACLE_PASS, ORACLE_DSN
    """
    usuario = usuario or os.getenv("ORACLE_USER")
    senha = senha or os.getenv("ORACLE_PASS")
    dsn = dsn or os.getenv("ORACLE_DSN")

    if not usuario or not senha or not dsn:
        raise ValueError("Credenciais ou DSN não fornecidos nem encontrados nas variáveis de ambiente.")

    try:
        con = oracledb.connect(
            user=usuario,
            password=senha,
            dsn=dsn
        )
        print(f"✅ Conexão realizada com sucesso em {dsn}")
        return con

    except oracledb.Error as e:
        print("❌ Erro ao conectar no Oracle:", e)
        return None
