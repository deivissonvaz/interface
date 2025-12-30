# seu_projeto/pdf_processor.py

import os
import re
import csv
import json
import traceback
from pathlib import Path
from typing import Optional, List, Tuple, Set, TypedDict
from functools import partial
import fitz
from tqdm import tqdm

# Importações de módulos locais
from utils import normalize_text, clean_digits, regex_tolerante, pixmap_to_pil, similar_autorizacao, HAVE_TESSERACT, pytesseract # type: ignore
from config import ProjectPaths # Apenas para typing se necessário, mas as funções recebem Path

# def extrair_autorizacoes_oficio(oficio_path_or_dir: Path) -> List[Tuple[int, str, str, str]]:
#     # (Mantenha a implementação original da função)
#     """
#     Extrai informações de autorizações (indice, data, numero_autorizacao, nome_pdf)
#     de um ofício (PDF) ou de um diretório contendo PDFs.
#     """
#     # ... código original da extrair_autorizacoes_oficio ...
#     oficio_path_or_dir = Path(oficio_path_or_dir)
#     if not oficio_path_or_dir.exists():
#         return []
#
#     regex_idx = re.compile(r"^\d{1,4}$")
#     regex_data = re.compile(r"\d{2}/\d{2}/\d{4}")
#     regex_aut = re.compile(r"(?:\d{3}[.\s\u00A0-]?){4}\d{3}|\d{15}")
#
#     autorizacoes: List[Tuple[int, str, str, str]] = []
#
#     pdf_files = [oficio_path_or_dir] if oficio_path_or_dir.is_file() else sorted([
#         p for p in oficio_path_or_dir.iterdir() if p.suffix.lower() == ".pdf"
#     ])
#
#     for pdf in pdf_files:
#         try:
#             with fitz.open(pdf) as doc:
#                 for page in doc:
#                     text = normalize_text(page.get_text("text"))
#                     if not text:
#                         continue
#
#                     tokens = re.split(r"\s+", text)
#                     i = 0
#                     while i < len(tokens) - 2:
#                         t_idx, t_data, t_aut = tokens[i: i + 3]
#
#                         if regex_idx.match(t_idx) and regex_data.fullmatch(t_data) and regex_aut.fullmatch(t_aut):
#                             autorizacoes.append((int(t_idx), t_data, clean_digits(t_aut), pdf.name))
#                             i += 3
#                         else:
#                             i += 1
#         except Exception:
#             traceback.print_exc()
#             continue
#
#     return autorizacoes

import tempfile # Novo módulo


def merge_pdfs(out_path: Path, pdf_input_dir: Path) -> List[Tuple[str, int]]:
    """
    Concatena todos os arquivos PDF de `pdf_input_dir` em um único PDF salvo em `out_path`,
    usando um arquivo temporário para evitar problemas de handle de arquivo.
    """

    # REMOVIDO: O bloco 'Verificação e Limpeza' com time.sleep(10) e os.remove().
    # Isso será substituído pela substituição atômica no final.

    pdf_files = sorted([p for p in pdf_input_dir.iterdir() if p.suffix.lower() == ".pdf"])
    merged_doc = fitz.open()
    page_map: List[Tuple[str, int]] = []

    for pdf in pdf_files:
        try:
            # Uso do 'with' está correto para os inputs
            with fitz.open(pdf) as part:
                merged_doc.insert_pdf(part)
                page_map += [(pdf.name, page_num + 1) for page_num in range(len(part))]
        except Exception:
            traceback.print_exc()
            continue

    # Garante que o diretório exista
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------
    # NOVO: Salvamento seguro usando arquivo temporário
    # -----------------------------------------------------------

    # 1. Cria um caminho temporário no mesmo diretório
    temp_path = out_path.parent / (out_path.name + ".temp")

    try:
        # 2. Salva o documento mesclado no arquivo temporário
        merged_doc.save(str(temp_path))

        # 3. CRÍTICO: Fecha o documento para liberar o handle.
        merged_doc.close()

        # 4. Substituição atômica: remove o arquivo original (se existir)
        # e renomeia o temporário.
        # Isso garante que o arquivo antigo seja liberado antes de tentar
        # renomear o novo, minimizando o risco de WinError 32.
        if out_path.exists():
            os.remove(out_path)
            print(f"Arquivo anterior removido com sucesso: {out_path.name}")  # Mantendo o log

        os.rename(temp_path, out_path)

    except OSError as e:
        # Trata o erro de permissão que pode ocorrer durante o rename/remove
        print(f"ERRO FATAL DE PERMISSÃO: Falha ao finalizar o arquivo {out_path.name}: {e}")
        # Tenta remover o temporário para não deixar lixo
        if temp_path.exists():
            os.remove(temp_path)
        raise  # Levanta a exceção para que o chamador saiba que falhou

    return page_map

def convert_pdf_to_images_and_map(
        merged_pdf_path: Path,
        output_dir: Path,
        pagina_map: List[Tuple[str, int]],
        lista_autorizacoes_ref: Optional[Set[str]] = None,
        max_dpi: int = 300,
        max_pages: Optional[int] = None,
        progress_callback=None,
) -> Path:
    # (Mantenha a implementação original da função, usando as funções de utils)
    """
    Converte cada página do PDF mesclado em imagem, tenta detectar o número de autorização
    e cria um CSV de mapeamento.
    """
    # ... código original da convert_pdf_to_images_and_map ...
    output_dir.mkdir(parents=True, exist_ok=True)
    map_csv = output_dir / "mapeamento_paginas.csv"

    lista_ref_set = {clean_digits(x) for x in (lista_autorizacoes_ref or set()) if
                     clean_digits(x)} if lista_autorizacoes_ref else None

    pdf = fitz.open(str(merged_pdf_path))
    total_pages = len(pdf) if max_pages is None else min(len(pdf), max_pages)

    autorizacao_atual: Optional[str] = None
    pagina_seq = 0

    with (open(map_csv, "w", newline="", encoding="utf-8") as f):
        writer = csv.writer(f)
        writer.writerow([
            "pdf_origem", "pagina_original", "nome_imagem",
            "autorizacao_detectada", "autorizacao_final", "method"
        ])

        for i in range(total_pages):
            if progress_callback:
                try:
                    progress_callback(i + 1, total_pages)
                except:
                    pass

            page = pdf.load_page(i)
            numero_encontrado: Optional[str] = None
            method: Optional[str] = None

            try:
                # 1. Tentativa por Extração de Texto Nativo
                raw_text = page.get_text("text") or ""
                text = normalize_text(raw_text)

                for m in regex_tolerante.finditer(text):
                    cand = clean_digits(m.group(0))

                    if (
                            not cand
                            or len(cand) != 15
                            or not cand.startswith("99")
                            or (lista_ref_set and cand not in lista_ref_set)
                    ):
                        continue

                    numero_encontrado = cand
                    method = "text_extraction"
                    break

                # 2. Fallback para OCR
                if not numero_encontrado and HAVE_TESSERACT:
                    ocr_dpi = max(300, max_dpi)
                    pix = page.get_pixmap(dpi=ocr_dpi)
                    img = pixmap_to_pil(pix)

                    try:
                        ocr_text = pytesseract.image_to_string(img, config="--psm 6")
                    except:
                        ocr_text = ""

                    ocr_text = normalize_text(ocr_text)

                    for m in regex_tolerante.finditer(ocr_text):
                        cand = clean_digits(m.group(0))
                        if (not cand or len(cand) != 15
                            or not cand.startswith("99")
                            or (lista_ref_set and cand not in lista_ref_set)
                            ):
                            continue

                        if lista_ref_set:
                            if cand in lista_ref_set:
                                numero_encontrado = cand
                                method = "ocr"
                                break
                            match = similar_autorizacao(cand, lista_ref_set, cutoff=0.85)
                            if match:
                                numero_encontrado = match
                                method = "ocr_matched"
                                break
                        else:
                            numero_encontrado = cand
                            method = "ocr"
                            break

            except Exception:
                traceback.print_exc()
                method = (method or "") + "_error"

            # 3. Determinação da Autorização Final (Continuidade)
            if numero_encontrado:
                if numero_encontrado != autorizacao_atual:
                    pagina_seq = 1
                else:
                    pagina_seq += 1
                autorizacao_atual = numero_encontrado
                numero_final = numero_encontrado
            else:
                if autorizacao_atual:
                    pagina_seq += 1
                    numero_final = autorizacao_atual
                else:
                    pagina_seq = 1
                    numero_final = None

            # 4. Formatação do Nome da Imagem
            auth_name_part = numero_final or 'sem_autorizacao'
            nome_imagem = f"{auth_name_part}_seq{pagina_seq:02d}_p{(i + 1):04d}.jpg"
            out_path = output_dir / nome_imagem

            # 5. Salvar Imagem
            try:
                pix = page.get_pixmap(dpi=max_dpi)
                pix.save(str(out_path))
            except:
                from PIL import Image
                Image.new("RGB", (800, 1000), (255, 255, 255)).save(str(out_path))
                method = (method or "") + "_img_error"

            # 6. Gravar Linha no CSV
            try:
                pdf_origem, pag_orig = pagina_map[i]
            except IndexError:
                pdf_origem, pag_orig = "desconhecido", -1

            writer.writerow([
                pdf_origem, pag_orig, nome_imagem,
                numero_encontrado, (numero_final or ""), (method or "")
            ])

    pdf.close()
    return map_csv

# --- Funções Auxiliares (Assumidas no ambiente do usuário) ---
# Necessárias para que a função principal seja executável
def normalize_text(text: str) -> str:
    """
    Função auxiliar que limpa e normaliza o texto extraído do PDF.
    Mantém a lógica de substituir quebras de linha/tabulação por espaço simples.
    """
    text = text.replace('\n', ' ').replace('\t', ' ')
    # Garante que múltiplos espaços sejam tratados como um único delimitador de token
    return ' '.join(text.split())


def clean_digits(text: str) -> str:
    """
    Função auxiliar que remove caracteres separadores do número de autorização,
    como ponto, espaço e hífen, mantendo apenas os dígitos.
    """
    # Remove pontos, espaços, espaço não separável (\u00A0), e hífens.
    return re.sub(r'[.\s\u00A0-]', '', text)


# --- Função Refatorada ---
def extrair_autorizacoes_oficio(oficio_path_or_dir: Path) -> List[Tuple[int, str, str, str]]:
    """
    Extrai informações de autorizações (indice, data, numero_autorizacao, nome_pdf)
    de um ofício (PDF) ou de um diretório contendo PDFs.

    Refatorada para ser FLEXÍVEL e não depender da ordem exata das colunas (Data e Autorização).
    """
    oficio_path_or_dir = Path(oficio_path_or_dir)
    if not oficio_path_or_dir.exists():
        return []

    # Regex originais:
    regex_idx = re.compile(r"^\d{1,4}$")  # Índice (1 a 4 dígitos)
    regex_data = re.compile(r"\d{2}/\d{2}/\d{4}")  # Data (DD/MM/YYYY)
    # Número de Autorização (15 dígitos, com ou sem separadores)
    regex_aut = re.compile(r"(?:\d{3}[.\s\u00A0-]?){4}\d{3}|\d{15}")

    autorizacoes: List[Tuple[int, str, str, str]] = []

    def classify_token(token: str) -> str:
        """Classifica o token como 'IDX', 'DATE', 'AUT' ou 'OTHER'."""
        if regex_idx.fullmatch(token):
            return 'IDX'
        if regex_data.fullmatch(token):
            return 'DATE'
        if regex_aut.fullmatch(token):
            return 'AUT'
        return 'OTHER'

    pdf_files = [oficio_path_or_dir] if oficio_path_or_dir.is_file() else sorted([
        p for p in oficio_path_or_dir.iterdir() if p.suffix.lower() == ".pdf"
    ])

    for pdf in pdf_files:
        try:
            with fitz.open(pdf) as doc:
                for page in doc:
                    text = normalize_text(page.get_text("text"))
                    if not text:
                        continue

                    tokens = re.split(r"\s+", text)
                    i = 0
                    while i < len(tokens) - 2:
                        t1, t2, t3 = tokens[i: i + 3]

                        # 1. Classifica os 3 tokens
                        triplet_data = [
                            (t1, classify_token(t1)),
                            (t2, classify_token(t2)),
                            (t3, classify_token(t3))
                        ]
                        types = [data[1] for data in triplet_data]

                        # 2. Verifica se o conjunto de tipos é exatamente {'IDX', 'DATE', 'AUT'}
                        # A ordenação garante que o conjunto contenha 1 de cada tipo,
                        # independentemente da ordem.
                        is_valid_triplet = sorted(types) == ['AUT', 'DATE', 'IDX']

                        if is_valid_triplet:
                            # 3. Atribui os tokens às variáveis corretas com base no tipo
                            # Note que o índice de busca é 0, pois garantimos que
                            # só haverá 1 de cada tipo se a verificação for True.
                            t_idx = [t for t, type in triplet_data if type == 'IDX'][0]
                            t_data = [t for t, type in triplet_data if type == 'DATE'][0]
                            t_aut = [t for t, type in triplet_data if type == 'AUT'][0]

                            autorizacoes.append((int(t_idx), t_data, clean_digits(t_aut), pdf.name))
                            i += 3  # Avança 3 posições (match encontrado)
                        else:
                            i += 1  # Avança 1 posição (match não encontrado)
        except Exception:
            traceback.print_exc()
            continue

    return autorizacoes