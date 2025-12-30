import pandas as pd
import re
from conexao_banco import criar_conexao
from typing import List, Callable, Optional, Dict, Any
import warnings

warnings.filterwarnings("ignore")

# Definição de tipo para o callback
ProgressCallback = Callable[[int, int, str], None]

# Query base SEM a cláusula WHERE (será adicionada dinamicamente)
SQL_QUERY_BASE = """
    SELECT
        s.NU_AUTORIZACAO AS "Num. Autorização",
        CASE
            WHEN rsm.CO_RETORNO_ESTORNO IS NULL OR rsm.CO_RETORNO_ESTORNO = '01EM'
            THEN 'Não estornado'
            ELSE 'Estornado'
        END AS "Indica-estorno",
        s.DT_SOLICITACAO AS "Data/Hora",
        s.CO_CUPOM_FISCAL AS "Cupom Fiscal",
        s.NU_CPF AS "CPF",
        tps.NO_PESSOA AS "Nome do Paciente",
        CASE
            WHEN tpf.TP_SEXO = '1' THEN 'Masculino'
            WHEN tpf.TP_SEXO = '2' THEN 'Feminino'
            ELSE 'Não informado'
        END AS "Sexo",
        tpf.DT_NASCIMENTO AS "Data de Nascimento",
        FLOOR(MONTHS_BETWEEN(s.DT_AUTORIZACAO, tpf.DT_NASCIMENTO) / 12) AS "Idade no Atendimento",
        tob.DT_OBITO AS "Data Óbito",
        CASE
            WHEN tpf.TP_SITUACAO_CPF = 3 THEN 'Óbito'
            ELSE 'Vivo'
        END AS "St Óbito",
        s.NU_CRM AS "CRM",
        s.SG_UF_CRM AS "UF CRM",
        tcr.NO_MEDICO AS "Nome Médico",
        s.DT_EMISSAO_RECEITA AS "Data da Prescrição",
        rsm.CO_CODIGO_BARRA AS "Código Barra",
        pa.DS_PRINCIPIO_ATIVO AS "Princípio Ativo",
        tm.NO_MEDICAMENTO AS "Medicamento",
        tm.TP_MEDICAMENTO AS "Tipo Medicamento",
        rsm.QT_SOLICITADA AS "Qtd Solicitada",
        rsm.QT_AUTORIZADA AS "Qtd Autorizada",
        rsm.VL_PRECO_SUBSIDIADO AS "Valor Pago pelo MS"

    FROM 
        DBPOPFARMA.TB_SOLICITACAO s
    JOIN 
        DBPOPFARMA.RL_SOLICITACAO_MEDICAMENTO rsm ON s.CO_SOLICITACAO = rsm.CO_SOLICITACAO
    JOIN 
        DBPOPFARMA.RL_MEDICAMENTO_CONCENTRACAO rmc ON rmc.CO_CODIGO_BARRA = rsm.CO_CODIGO_BARRA
    JOIN 
        DBPOPFARMA.TB_PRINCIPIO_ATIVO pa ON pa.CO_PRINCIPIO_ATIVO = rmc.CO_PRINCIPIO_ATIVO
    LEFT JOIN 
        DBGERAL.TB_CRM tcr ON tcr.NU_CRM = s.NU_CRM
    LEFT JOIN 
        DBPESSOA.TB_PESSOA tps ON tps.NU_CPF_CNPJ_PESSOA = s.NU_CPF
    LEFT JOIN
        DBPESSOA.TB_PESSOA_FISICA tpf ON tpf.NU_CPF = s.NU_CPF
    LEFT JOIN
        DBGERAL.TB_OBITO tob ON tob.NU_CPF = s.NU_CPF
    JOIN 
        DBPOPFARMA.TB_MEDICAMENTO tm ON tm.CO_CODIGO_BARRA = rsm.CO_CODIGO_BARRA

    WHERE 
        s.NU_AUTORIZACAO IN ({placeholders}) -- {placeholders} será injetado
"""


def consultar_autorizacoes(
        lista_autorizacoes: List[str],
        progress_callback: Optional[ProgressCallback] = None
) -> pd.DataFrame:
    lista_resultados = []
    conexao = None
    total_autorizacoes = len(lista_autorizacoes)

    # Tamanho do lote. Mantemos, mas pode precisar de ajuste dependendo do banco.
    TAMANHO_LOTE = 500

    # Normaliza a lista de autorizações ANTES do loop de lotes
    autorizacoes_limpas = [re.sub(r'\D', '', str(aut)) for aut in lista_autorizacoes]

    try:
        # 1. Cria a conexão
        conexao = criar_conexao()

        if conexao is None:
            raise ConnectionError("Não foi possível criar a conexão com o banco.")

        # 2. Itera sobre as autorizações EM LOTES
        for i in range(0, total_autorizacoes, TAMANHO_LOTE):
            lote_autorizacoes = autorizacoes_limpas[i:i + TAMANHO_LOTE]
            autorizacoes_processadas = min(i + TAMANHO_LOTE, total_autorizacoes)

            # 🚨 Criação Dinâmica dos Placeholders (Parâmetros)
            # Para o driver Oracle, usamos :1, :2, :3, etc. para parâmetros posicionais.
            # O len(lote_autorizacoes) nos diz quantos placeholders precisamos.
            placeholders = ', '.join(f':{j + 1}' for j in range(len(lote_autorizacoes)))

            # Cria a query completa injetando os placeholders
            sql_query_lote = SQL_QUERY_BASE.format(placeholders=placeholders)

            # Chamada de Progresso - Início do Lote
            if progress_callback:
                num_lote = i // TAMANHO_LOTE + 1
                total_lotes = (total_autorizacoes + TAMANHO_LOTE - 1) // TAMANHO_LOTE
                status_msg = f"Consultando Lote {num_lote}/{total_lotes} ({autorizacoes_processadas}/{total_autorizacoes} autorizações)"
                progress_callback(autorizacoes_processadas, total_autorizacoes, status_msg)

            # 3. Executa a consulta de forma segura para o LOTE inteiro
            try:
                # 🚨 MUDANÇA CRÍTICA: Passamos a lista/tupla de valores diretamente como `params`.
                # Como usamos placeholders posicionais (:1, :2, ...), o pandas/driver
                # usará a lista de valores na ordem.
                df_temp = pd.read_sql(
                    sql_query_lote,
                    conexao,
                    params=lote_autorizacoes  # Passamos a lista Python diretamente
                )

                # Certifica-se de que o DataFrame não está vazio (pode acontecer se nenhum registro for encontrado)
                if not df_temp.empty:
                    lista_resultados.append(df_temp)

            except Exception as e:
                # Trata erros no lote, loga e tenta continuar para o próximo lote
                print(f"⚠️ Erro ao consultar LOTE de autorizações (índice {i}): {e}")
                if progress_callback:
                    progress_callback(autorizacoes_processadas, total_autorizacoes,
                                      f"Erro no Lote {num_lote}. Continuando...")

        # 4. Concatena os resultados
        if lista_resultados:
            df_primario = pd.concat(lista_resultados, ignore_index=True)
        else:
            # Garante que um DataFrame vazio seja retornado se nada foi encontrado
            df_primario = pd.DataFrame()

            # Chamada de Progresso - Conclusão
        if progress_callback:
            progress_callback(total_autorizacoes, total_autorizacoes, "Consulta ao Banco Concluída.")

        return df_primario

    except ConnectionError as ce:
        print(f"❌ Erro de Conexão: {ce}")
        return pd.DataFrame()
    except Exception as e:
        # A exceção "No objects to concatenate" deve ser capturada aqui se `lista_resultados` estiver vazia
        # (mas o tratamento acima previne isso). Deixamos o log genérico.
        print(f"❌ Ocorreu um erro inesperado: {e}")
        return pd.DataFrame()
    finally:
        # 5. Garante o fechamento da conexão
        if conexao:
            conexao.close()


def buscar_razao_social_por_cnpj(cnpj: str) -> Optional[str]:
    """
    Busca a razão social de uma farmácia no banco de dados pelo CNPJ.
    
    Args:
        cnpj: CNPJ da farmácia (apenas dígitos, 14 caracteres)
    
    Returns:
        Razão social se encontrada, None caso contrário
    """
    conexao = None
    
    # Limpa o CNPJ (remove caracteres não-dígitos)
    cnpj_limpo = re.sub(r'\D', '', str(cnpj))
    
    # Valida o comprimento
    if len(cnpj_limpo) != 14:
        return None
    
    try:
        # Cria a conexão
        conexao = criar_conexao()
        
        if conexao is None:
            print(f"⚠️ Não foi possível criar conexão com o banco para buscar CNPJ {cnpj_limpo}")
            return None
        
        # Query para buscar a razão social pelo CNPJ na tabela de farmácias
        sql_query = """
            SELECT NO_RAZAO_SOCIAL
            FROM DBPOPFARMA.TB_FARMACIA
            WHERE NU_CNPJ = :1
            AND ROWNUM = 1
        """
        
        df_resultado = pd.read_sql(sql_query, conexao, params=[cnpj_limpo])
        
        if not df_resultado.empty:
            razao_social = df_resultado.iloc[0, 0]
            return str(razao_social).strip()
        else:
            print(f"⚠️ CNPJ {cnpj_limpo} não encontrado em DBPOPFARMA.TB_FARMACIA")
            return None
    
    except Exception as e:
        print(f"❌ Erro ao buscar razão social para CNPJ {cnpj_limpo}: {e}")
        return None
    
    finally:
        # Garante o fechamento da conexão
        if conexao:
            conexao.close()

def formatar_cnpj(cnpj: str) -> str:
    """Formata o CNPJ (14 dígitos) para o padrão XX.XXX.XXX/XXXX-XX."""
    cnpj_digitos = re.sub(r'\D', '', str(cnpj))
    if len(cnpj_digitos) == 14:
        return f"{cnpj_digitos[:2]}.{cnpj_digitos[2:5]}.{cnpj_digitos[5:8]}/{cnpj_digitos[8:12]}-{cnpj_digitos[12:]}"
    return cnpj_digitos


def formatar_cep(cep: str) -> str:
    """Formata o CEP (8 dígitos) para o padrão XX.XXX-XXX."""
    cep_digitos = re.sub(r'\D', '', str(cep))
    if len(cep_digitos) == 8:
        return f"{cep_digitos[:2]}.{cep_digitos[2:5]}-{cep_digitos[5:]}"
    return cep_digitos

def buscar_dados_empresa(cnpj: str) -> Optional[Dict[str, Any]]:
    """
    Busca dados completos de uma empresa no banco de dados pelo CNPJ,
    utilizando a query com JOIN fornecida.

    Args:
        cnpj: CNPJ da empresa (string, pode conter ou não formatação).

    Returns:
        Um dicionário com os dados da empresa se encontrada, ou None caso contrário.
    """
    conexao = None

    # Limpa o CNPJ (remove caracteres não-dígitos)
    cnpj_limpo = re.sub(r'\D', '', str(cnpj))

    # Valida o comprimento
    if len(cnpj_limpo) != 14:
        print(f"⚠️ CNPJ {cnpj} inválido após limpeza: deve ter 14 dígitos.")
        return None

    try:
        # Cria a conexão (supondo que a função criar_conexao() está disponível)
        conexao = criar_conexao()

        if conexao is None:
            print(f"⚠️ Não foi possível criar conexão com o banco para buscar CNPJ {cnpj_limpo}")
            return None

        # Query fornecida pelo usuário, utilizando JOIN com TB_MUNICIPIO
        sql_query = """
            SELECT 
                tf.NO_RAZAO_SOCIAL,
                tf.NU_CNPJ,
                tf.DS_ENDERECO,
                tf.NO_BAIRRO,
                tf.NU_CEP,
                tm.NO_MUNICIPIO,
                tm.SG_UF
            FROM 
                DBPOPFARMA.TB_FARMACIA tf
            JOIN 
                DBGERAL.TB_MUNICIPIO tm ON tf.CO_MUNICIPIO_IBGE = tm.CO_MUNICIPIO_IBGE
            WHERE tf.NU_CNPJ = :1
            AND ROWNUM = 1
        """

        # Carrega o resultado para um DataFrame
        df_resultado = pd.read_sql(sql_query, conexao, params=[cnpj_limpo])

        if not df_resultado.empty:
            dados = df_resultado.iloc[0].to_dict()

            # --- Montagem e Formatação dos Dados ---

            # Endereço Completo: Combina DS_ENDERECO e Bairro
            endereco = str(dados.get('DS_ENDERECO', '')).strip()
            bairro = str(dados.get('NO_BAIRRO', '')).strip()

            # Monta o endereço: "Logradouro, Número, Complemento - Bairro"
            endereco_completo = f"{endereco} - {bairro}" if endereco and bairro else endereco or bairro

            # Formatação e Montagem Final
            resultado_final = {
                'razao_social': str(dados.get('NO_RAZAO_SOCIAL', '')).strip(),
                'cnpj': formatar_cnpj(str(dados.get('NU_CNPJ', '')).strip()),
                'endereco_completo': endereco_completo.strip(),
                'cep': formatar_cep(str(dados.get('NU_CEP', '')).strip()),
                'municipio_uf': f"{str(dados.get('NO_MUNICIPIO', '')).strip()}/{str(dados.get('SG_UF', '')).strip()}"
            }

            return resultado_final
        else:
            print(f"⚠️ CNPJ {cnpj_limpo} não encontrado em DBPOPFARMA.TB_FARMACIA")
            return None

    except Exception as e:
        print(f"❌ Erro ao buscar dados para CNPJ {cnpj_limpo}: {e}")
        return None

    finally:
        # Garante o fechamento da conexão
        if conexao:
            conexao.close()

