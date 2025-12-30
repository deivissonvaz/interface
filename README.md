# 📋 Processador de Autorizações - PFPB

Sistema web completo para processamento, análise e rastreamento de autorizações (PFPB) em documentos PDF. Desenvolvido com Flask, Bootstrap e PostgreSQL.

## 🎯 Funcionalidades Principais

### 📁 Gestão de Projetos

- ✅ Criar novos projetos com metadados (razão social, CNPJ, NUP SEI)
- ✅ Abrir e gerenciar projetos existentes
- ✅ Salvar projetos em arquivo ZIP comprimido
- ✅ Carregar projetos de arquivo ZIP
- ✅ Visualizar status e detalhes dos projetos

### 📄 Processamento de PDFs

- ✅ Upload em lote de PDFs (processo e ofício)
- ✅ Conversão automática de páginas em imagens
- ✅ Unificação de múltiplos PDFs
- ✅ Extração e mapeamento de autorizações
- ✅ Suporte a CSV de referência de autorizações

### 🔍 Análise de Autorizações

- ✅ Visualização organizada de autorizações (Positivas, Negativas, Exóticas)
- ✅ Display com galeria de imagens por autorização
- ✅ Zoom, rotação e comparação lado a lado de imagens
- ✅ Acesso aos detalhes da autorização (medicamentos, quantidades, valores)

### 📝 Registro de Ocorrências

- ✅ Lista completa de ocorrências padrão pré-configuradas
- ✅ Adição de ocorrências personalizadas
- ✅ Ocorrências especiais (Intercambiabilidade)
- ✅ Validação: "Sem ocorrências" é excludente com outras ocorrências
- ✅ Persistência de ocorrências em CSV

### 👥 Sistema de Usuários

- ✅ Autenticação com login e senha
- ✅ Gerenciamento de usuários (Admin)
- ✅ Controle de acesso baseado em roles (Admin/Usuário)
- ✅ Alteração de senha
- ✅ Log de auditoria de operações

### 📊 Downloads e Relatórios

- ✅ Download de autorizações do ofício em CSV
- ✅ Download de imagens convertidas em ZIP
- ✅ Rastreamento de progresso nas autorizações

## 🛠️ Tecnologias Utilizadas

### Backend

- **Python 3.8+**
- **Flask** - Framework web
- **SQLAlchemy** - ORM para banco de dados
- **PostgreSQL** ou **SQLite** - Banco de dados relacional
  - PostgreSQL: Recomendado para produção
  - SQLite: Padrão para desenvolvimento
- **Pandas** - Processamento de dados (CSV, Excel)
- **Pillow** - Processamento de imagens
- **PyPDF2** - Manipulação de PDFs

### Frontend

- **Bootstrap 5** - Framework CSS responsivo
- **Jinja2** - Template engine
- **JavaScript vanilla** - Interatividade
- **Font Awesome 6** - Ícones
- **Drag & Drop** - Upload de arquivos

## 📦 Instalação e Configuração

### 1. Pré-requisitos

- Python 3.8 ou superior
- PostgreSQL 12 ou superior
- Git

### 2. Clonar o Repositório

```bash
git clone https://github.com/deivissonvaz/interface_processo
cd interface_processo
```

### 3. Criar Ambiente Virtual

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS/Linux
source venv/bin/activate
```

### 4. Instalar Dependências

```bash
pip install -r requirements.txt
```

### 5. Configurar Variáveis de Ambiente

Criar arquivo `.env` na raiz do projeto:

**Opção A: Para Desenvolvimento (SQLite + Oracle PopFarma)**

```env
# Flask
FLASK_ENV=development
FLASK_APP=app.py
SECRET_KEY=sua-chave-secreta-aqui

# Oracle (Obrigatório para consultas ao banco)
ORACLE_CLIENT_LIB=C:\oracle\instantclient
ORACLE_USER=CPF12345678910
ORACLE_PASS=senhaabcdef
ORACLE_DSN=(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=exaccrjdr-scan.saude.gov)(PORT=1521))(CONNECT_DATA=(SERVER=DEDICATED)(SERVICE_NAME=DFPO1DR.saude.gov)(FAILOVER_MODE=(TYPE=select)(METHOD=basic))))
```

**Opção B: Para Produção (PostgreSQL + Oracle)**

```env
# Flask
FLASK_ENV=production
FLASK_APP=app.py
SECRET_KEY=sua-chave-secreta-muito-forte-e-longa-aqui

# Banco de Dados
DATABASE_URL=postgresql://usuario:senha@localhost:5432/processador_autorizacoes

# Oracle (Obrigatório para consultas ao banco)
ORACLE_CLIENT_LIB=C:\oracle\instantclient
ORACLE_USER=CPF12345678910
ORACLE_PASS=senhaabcdef
ORACLE_DSN=(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=exaccrjdr-scan.saude.gov)(PORT=1521))(CONNECT_DATA=(SERVER=DEDICATED)(SERVICE_NAME=DFPO1DR.saude.gov)(FAILOVER_MODE=(TYPE=select)(METHOD=basic))))
```

**Nota sobre Banco de Dados:**

- Se `DATABASE_URL` não estiver definido, o sistema usará **SQLite** (`users.db` na raiz do projeto)
- Para usar PostgreSQL, configure as variáveis acima
- PostgreSQL é recomendado para aplicações em produção com múltiplos usuários

**Nota sobre Oracle:**

- As variáveis `ORACLE_*` são **obrigatórias** para executar consultas ao banco de dados do PFPB (DBPOPFARMA)
- Sem essas credenciais, a funcionalidade de "Consultar Banco de Dados" não funcionará
- `ORACLE_CLIENT_LIB` deve apontar para o diretório de instalação do Oracle Instant Client
- Solicite as credenciais (`ORACLE_USER`, `ORACLE_PASS`, `ORACLE_DSN`) ao administrador do banco de dados (DATASUS)

### 6. Criar Banco de Dados (Apenas para PostgreSQL)

**Se estiver usando SQLite:**
Nenhuma configuração necessária. O banco `users.db` será criado automaticamente na primeira execução.

**Se estiver usando PostgreSQL:**

```bash
# Criar banco de dados PostgreSQL
createdb processador_autorizacoes

# Executar migrações (se houver)
flask db upgrade
```

### 7. Inicializar Usuário Admin

```bash
python -c "from app import create_app; from modelos.user_model import User; app = create_app();
with app.app_context():
    admin = User(email='admin@exemplo.com', nome_completo='Admin', is_admin=True)
    admin.set_password('senha123')
    # Salvar no banco"
```

### 8. Executar a Aplicação

```bash
python app.py
```

Acessar em: `http://localhost:5000`

## 📚 Estrutura do Projeto

```
interface_processo/
├── app.py                          # Arquivo principal da aplicação
├── config.py                       # Configurações (diretórios, constantes)
├── conexao_banco.py               # Conexão com banco de dados
├── extensions.py                   # Extensões Flask (SQLAlchemy, etc)
├── utils.py                        # Funções utilitárias
├── pdf_processor.py               # Processamento de PDFs
│
├── modelos/                        # Modelos do banco de dados
│   ├── user_model.py             # Modelo de usuário
│   └── log.py                    # Modelo de auditoria
│
├── routes/                         # Rotas da aplicação
│   ├── main_routes.py            # Rotas principais
│   ├── auth_routes.py            # Rotas de autenticação
│   └── admin_routes.py           # Rotas administrativas
│
├── templates/                      # Templates Jinja2
│   ├── base.html                 # Template base
│   ├── imagens_autorizacoes.html # Visualização de autorizações
│   ├── detalhe_autorizacao_iframe.html    # Detalhes da autorização
│   ├── ocorrencias_autorizacao_iframe.html # Registro de ocorrências
│   ├── list_projects.html        # Lista de projetos
│   ├── login.html                # Login
│   └── ...                       # Outros templates
│
├── static/                         # Arquivos estáticos
│   └── favicon.png               # Ícone da aplicação
│
├── projects/                       # Dados dos projetos (gerado em runtime)
│   └── {project-id}/
│       ├── input/
│       │   ├── pdf_processo/    # PDFs carregados
│       │   ├── oficio_dir/      # Ofício
│       │   ├── autorizacoes_ref_csv/  # CSVs de referência
│       │   └── pdf_unico/       # PDF unificado
│       └── output/
│           └── paginas_convertidas_padrao/  # Imagens convertidas
│
├── logs/                           # Logs da aplicação
├── requirements.txt               # Dependências Python
└── README.md                      # Este arquivo
```

## 🚀 Uso da Aplicação

### Fluxo Básico

1. **Login**: Autenticar com usuário e senha
2. **Novo Projeto**: Criar um novo projeto informando dados da farmácia
3. **Importar Processo**: Upload dos PDFs do processo e ofício
4. **Visualizar Autorizações**: Revisar autorizações encontradas
5. **Registrar Ocorrências**: Adicionar observações para cada autorização
6. **Download**: Exportar dados e imagens processados

### Gerenciamento de Ocorrências

**Adicionando Ocorrências:**

- Duplo clique em ocorrência padrão para selecionar
- Texto livre em campo "Ocorrência Personalizada"
- Intercambiabilidade com prefixo automático

**Validações:**

- "Sem ocorrências" é excludente (não permite outras)
- Ao remover, item volta na posição original
- Salvamento em CSV para persistência

## 🔐 Autenticação e Autorização

### Roles de Usuário

| Role    | Permissões                                                     |
| ------- | -------------------------------------------------------------- |
| Admin   | Gerenciar usuários, visualizar logs de auditoria, acesso total |
| Usuário | Criar e gerenciar projetos, processar autorizações             |

### Login Obrigatório

- Todas as rotas (exceto `/` e login) requerem autenticação
- Sessão persiste por navegador
- Logout limpa a sessão

## 📋 Variáveis de Ambiente

### Variáveis Flask (Obrigatórias)

| Variável       | Descrição                         | Exemplo                             | Obrigatório |
| -------------- | --------------------------------- | ----------------------------------- | ----------- |
| `FLASK_ENV`    | Ambiente (development/production) | development                         | ✓           |
| `FLASK_APP`    | Arquivo principal                 | app.py                              | ✓           |
| `SECRET_KEY`   | Chave secreta para sessões        | abc123xyz...                        | ✓           |
| `DATABASE_URL` | URL do banco de dados             | postgresql://user:pass@localhost/db | ✗\*         |

\*Se não definido, o sistema usa SQLite como padrão

**Nota:** `SQLALCHEMY_DATABASE_URI` é preenchida automaticamente a partir de `DATABASE_URL`. Não é necessário configurar manualmente.

### Exemplos de DATABASE_URL:

**SQLite:**

```
sqlite:///users.db              # Relativo à raiz do projeto
sqlite:////tmp/users.db         # Caminho absoluto
```

**PostgreSQL:**

```
postgresql://user:password@localhost:5432/database_name
postgresql://user:password@192.168.1.10:5432/processador_autorizacoes
```

### Variáveis Oracle para acesso ao DBPOPFARMA (Obrigatórias para Consultas)

| Variável            | Descrição                          | Exemplo                                                                               | Obrigatório |
| ------------------- | ---------------------------------- | ------------------------------------------------------------------------------------- | ----------- |
| `ORACLE_CLIENT_LIB` | Caminho para Oracle Instant Client | `C:\oracle\instantclient`                                                             | ✓           |
| `ORACLE_USER`       | Usuário do banco Oracle PopFarma   | `CPF12345678910`                                                                      | ✓           |
| `ORACLE_PASS`       | Senha do usuário Oracle            | `senhaabcdef`                                                                         | ✓           |
| `ORACLE_DSN`        | String de conexão TNS (completa)   | `(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=exaccrjdr-scan.saude.gov)(PORT=1521))...)` | ✓           |

**Descrição:**

- **ORACLE_CLIENT_LIB**: Caminho absoluto para o diretório do Oracle Instant Client. Necessário para conectar ao banco PopFarma.
- **ORACLE_USER**: Usuário fornecido pelo administrador do banco de dados.
- **ORACLE_PASS**: Senha criptografada fornecida pelo administrador do banco de dados.
- **ORACLE_DSN**: String de conexão TNS que contém informações do servidor Oracle (host, porta, service name, failover).

## 🐛 Troubleshooting

### Erro: Database connection refused

**Solução:** Verificar se PostgreSQL está rodando e DATABASE_URL está correto

### Erro: Template not found

**Solução:** Verificar se pasta `templates/` existe e templates estão presentes

### Erro: Module not found

**Solução:** Reinstalar dependências com `pip install -r requirements.txt`

### Favicon não aparece

**Solução:** Favicon.png deve estar em `static/favicon.png`

## 📝 Principais Ocorrências Padrão

O sistema inclui lista pré-configurada com mais de 50 ocorrências padrão, incluindo:

- Ausência de documentação
- Problemas de assinatura
- Divergências de dados
- Questões de procedimento administrativo
- Intercambiabilidade incorreta

## 🔄 Processamento de Imagens

- **Formato**: PNG com compressão
- **Resolução**: Mantém original dos PDFs
- **Organização**: Por autorização
- **Acesso**: Via galeria com zoom, rotação e comparação

## �️ Armazenamento de Dados

O sistema utiliza **dois tipos de armazenamento** para dados diferentes:

### Banco de Dados (Usuários e Auditoria)

- **SQLite** (padrão): Arquivo `users.db` na raiz do projeto
  - Ideal para desenvolvimento e testes
  - Sem dependências externas
  - Arquivo portável e fácil de backup
- **PostgreSQL** (produção): Banco de dados relacional
  - Melhor performance com múltiplos usuários
  - Gerenciamento avançado de permissões
  - Fácil integração com sistemas de backup corporativos

**O que é armazenado no banco:**

- Credenciais de usuários (hash de senha)
- Informações de roles (Admin/Usuário)
- Logs de auditoria (quem fez o quê, quando)
- Histórico de ações dos usuários

### Sistema de Arquivos (Dados do Processo)

- **Localização**: Pasta `projects/` na raiz do projeto
- **O que contém:**
  - PDFs carregados (input)
  - Imagens convertidas das páginas
  - CSVs de autorização e ocorrências
  - Metadados do projeto (metadata.json)

## �📊 Formato de Dados

### CSV de Detalhes de Autorizações (`dados_autorizacoes_detalhados.csv`)

Arquivo gerado automaticamente ao consultar o banco de dados com as autorizações encontradas/não encontradas. Contém informações detalhadas de cada autorização incluindo dados do paciente, medicamento, quantidades e valores:

```
Num. Autorização,Indica-estorno,Data/Hora,Cupom Fiscal,CPF,Nome do Paciente,Sexo,Data de Nascimento,Idade no Atendimento,Data Óbito,St Óbito,CRM,UF CRM,Nome Médico,Data da Prescrição,Código Barra,Princípio Ativo,Medicamento,Tipo Medicamento,Qtd Solicitada,Qtd Autorizada,Valor Pago pelo MS
998469595359654,Não estornado,2024-04-18 15:24:02,287350,27695534889,JOSEFA DOS SANTOS,Feminino,1980-03-19,44,,Vivo,2605588,PE,,2024-02-03,7500435127240,ABSORVENTE HIGIÊNICO,ABSORVENTE ALWAYS COBERTURA SUAVE - COM ABAS,6,40.0,40.0,19.2
```

**Origem:** Gerado dinamicamente pela consulta ao banco de dados DBPOPFARMA via função `consultar_autorizacoes()`. Não é um arquivo estático.

### CSV de Mapeamento de Páginas (`mapeamento_paginas.csv`)

Arquivo que mapeia o PDF original com as páginas convertidas em imagens:

```
pdf_origem,pagina_original,nome_imagem,autorizacao_detectada,autorizacao_final,method
docs_teste_2.pdf,1,998469559707702_seq01_p0001.jpg,998469559707702,998469559707702,text_extraction
docs_teste_2.pdf,2,998469559707702_seq02_p0002.jpg,,998469559707702,
```

### CSV de Ocorrências (`autorizacoes_ocorrencias.csv`)

Arquivo gerado quando ocorrências são registradas no sistema:

```
Data,Num. Autorização,Ocorrências,Valor pago pelo MS
26/01/2024,998.469.559.719.758,Nome do paciente no cupom vinculado divergente dos dados apresentados na receita.,"R$ 14,40"
26/01/2024,998.469.559.707.702,Sem ocorrências,"R$ 14,40"
2025-12-24,998.469.589.408.243,Ausência de toda a documentação solicitada (art 22 e 36),"R$ 8,97"
```

## 🚦 Status de Autorização

- **Positiva (Encontrada)**: Autorização localizada no PDF do processo
- **Negativa (Faltante)**: Referenciada no ofício mas não encontrada no PDF
- **Exótica (Extra)**: Encontrada no PDF mas não referenciada no ofício

## 📞 Suporte e Documentação

Para dúvidas ou problemas:

1. Consultar logs em `logs/`
2. Verificar status do Log de Auditoria (Admin → Log de Auditoria)
3. Contatar administrador do sistema

---

**Última atualização**: Dezembro de 2025
**Versão**: 1.0.0
