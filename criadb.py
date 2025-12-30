import sqlite3
import os
# Ajuste o nome do arquivo se necessário (ex: 'instance/users.db')
db_path = 'instance/users.db'
if not os.path.exists(db_path):
    print(f"Erro: Arquivo {db_path} não encontrado. Verifique se o caminho está correto.")
else:
    print(f"Conectando ao banco: {db_path}...")
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    try:
        # 1. Adicionar coluna level
        print("Adicionando coluna 'level'...")
        cursor.execute("ALTER TABLE log_entries ADD COLUMN level VARCHAR(20) DEFAULT 'INFO'")
        print("Sucesso.")
    except sqlite3.OperationalError as e:
        print(f"Aviso (level): {e}")
    try:
        # 2. Adicionar coluna ip_address
        print("Adicionando coluna 'ip_address'...")
        cursor.execute("ALTER TABLE log_entries ADD COLUMN ip_address VARCHAR(45)")
        print("Sucesso.")
    except sqlite3.OperationalError as e:
        print(f"Aviso (ip_address): {e}")
    conn.commit()
    conn.close()
    print("Migração concluída.")