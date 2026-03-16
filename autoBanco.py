"""
PNADC Trimestral → Supabase (Nordeste)
Otimizações:
  - COPY via psycopg2 (bulk insert real, ~10-50x mais rápido que upsert por chunk)
  - Staging table temporária + INSERT ... ON CONFLICT para upsert atômico
  - Leitura fixed-width com apenas as colunas necessárias
  - Sem apply(), sem loops desnecessários
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg2
from psycopg2 import sql

# ============================================================
# CONFIG
# ============================================================
ROOT = Path(r"D:\PROPHET\downloads_pnadc_trimestral")
assert ROOT.exists(), f"ROOT não encontrado: {ROOT}"

DATABASE_URL = os.environ["SUPABASE_DB_URL"]   # postgresql://user:pass@host:port/db

TARGET_ANO  = 2025
TARGET_TRIS = {4}

UFS_NE = {21, 22, 23, 24, 25, 26, 27, 28, 29}

VD2006_MAP: dict[int, str] = {
    1:  "0 a 4 anos",    2:  "5 a 9 anos",    3:  "10 a 13 anos",
    4:  "14 a 19 anos",  5:  "20 a 24 anos",  6:  "25 a 29 anos",
    7:  "30 a 34 anos",  8:  "35 a 39 anos",  9:  "40 a 44 anos",
    10: "45 a 49 anos",  11: "50 a 54 anos",  12: "55 a 59 anos",
    13: "60 a 64 anos",  14: "65 a 69 anos",  15: "70 a 74 anos",
    16: "75 a 79 anos",  17: "80 anos ou mais",
}

_TRI_ANO_RE = re.compile(r"_(0?[1-4])(\d{4})") #REGEX para extrair ano e trimestre do nome do arquivo, ex: "PNADC_2025T4.txt" → ano=2025, tri=4



# ============================================================
# HELPERS
# ============================================================
def _colspec(pos_1based: int, size: int) -> tuple[int, int]:
    s = pos_1based - 1                                           # pega a posição 1-based e converte para 0-based, para o pandas entender
    return (s, s + size)

def _log(msg: str, t0: float | None = None) -> None:
    suffix = f" | {time.perf_counter() - t0:.2f}s" if t0 else ""        # log de tempo decorrido se t0 for fornecido
    print(f"{msg}{suffix}", flush=True)

def extrair_ano_tri(path: Path) -> tuple[int, int]:
    m = _TRI_ANO_RE.search(path.name)
    if not m:
        raise ValueError(f"Trimestre/Ano não encontrado em: {path.name}")   # pegar o ano e trimestre do nome do arquivo usando regex, ex: "PNADC_2025T4.txt" → ano=2025, tri=4'
    return int(m.group(2)), int(m.group(1))

def parse_weight(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().replace({"": np.nan, "None": np.nan})
    has_dot = s.str.contains(r"\.", na=False)                                       # se tem ponto, é número normal (ex: "12345.67"), senão é número sem ponto com 8 casas decimais implícitas (ex: "1234567000000" → 12345.67)
    with_dot  = pd.to_numeric(s.where(has_dot,  np.nan), errors="coerce")
    without   = pd.to_numeric(s.where(~has_dot, np.nan), errors="coerce") / 1e8     # corrigir os números sem ponto dividindo por 100 milhões para colocar as casas decimais no lugar certo
    return with_dot.fillna(without)



# ============================================================
# LEITURA FIXED-WIDTH
# ============================================================
def ler_pnadc(path: Path, ano: int, tri: int) -> pd.DataFrame:
    pos2015t4 = (ano > 2015) or (ano == 2015 and tri >= 4)

    specs, names = zip(*[
        (_colspec(6,   2),  "UF"),
        (_colspec(50, 15),  "V1028"),
        (_colspec(95,  1),  "V2007"),
        (_colspec(107, 1),  "V2010"),
        (_colspec(403, 2),  "VD2006"),
        (_colspec(409, 1),  "VD4001"),
        (_colspec(410, 1),  "VD4002"),
        (_colspec(411, 1),  "VD4003"),
        (_colspec(413 if pos2015t4 else 412, 1), "VD4004"),
        (_colspec(414, 1),  "VD4005"),
        (_colspec(425, 1),  "VD4014"),
        (_colspec(125 if pos2015t4 else 123, 2), "V3009"),
    ])

    t0 = time.perf_counter()
    df = pd.read_fwf(path, colspecs=list(specs), names=list(names), dtype=str, header=None) # Ler o arquivo de texto usando pandas.read_fwf, que é otimizado para arquivos de 
    _log(f"  leitura ok | {len(df):,} linhas", t0)                                           # largura fixa, e selecionar apenas as colunas necessárias para economizar memória e tempo de processamento.                                       
    num_cols = [c for c in names if c != "V1028"]                                              # Todas as colunas são lidas como string inicialmente para evitar problemas de formatação, e a conversão para numérico é feita posteriormente. 
    df[num_cols] = df[num_cols].apply(pd.to_numeric, errors="coerce")  # converter as colunas numéricas (exceto V1028, que é o peso e tem um formato especial) usando pd.to_numeric, que converte valores não numéricos para NaN

    df["peso"] = parse_weight(df["V1028"])
    df["ano"]  = ano
    df["tri"]  = tri
    return df

# ============================================================
# AGREGAÇÃO
# ============================================================
def agrega(df: pd.DataFrame) -> pd.DataFrame:
    t0 = time.perf_counter()

    df = df.loc[df["peso"].notna() & (df["peso"] > 0) & df["UF"].isin(UFS_NE) & df["VD2006"].notna()].copy()

    df["faixa_idade"] = df["VD2006"].map(VD2006_MAP).fillna("Ignorado")

    i14 = (df["VD2006"] >= 4).astype(np.int8)
    na_forca = (i14 == 1) & (df["VD4001"] == 1)

    flags = {
        "na_forca":                  na_forca,
        "fora_forca":                (i14 == 1) & (df["VD4001"] == 2),
        "ocupados":                  na_forca  & (df["VD4002"] == 1),
        "desocupados":               na_forca  & (df["VD4002"] == 2),
        "desalento":                 (i14 == 1) & (df["VD4005"] == 1),
        "subocupacao":               (i14 == 1) & (df["VD4004"] == 1),
        "fora_forca_potencial":      (i14 == 1) & (df["VD4001"] == 2) & (df["VD4003"] == 1),
        "fora_forca_fora_potencial": (i14 == 1) & (df["VD4001"] == 2) & (df["VD4003"] == 2),
    }

    w = df["peso"]
    df["pop_w"] = w
    for col, mask in flags.items():
        df[col + "_w"] = w * mask.astype(np.int8)

    w_cols  = ["pop_w"] + [k + "_w" for k in flags]
    dims    = ["ano", "tri", "UF", "V2007", "V2010", "V3009", "faixa_idade"]

    out = (
        df.groupby(dims, dropna=False)[w_cols]
        .sum()
        .reset_index()
        .rename(columns={
            "UF":    "uf",
            "V2007": "sexo",
            "V2010": "raca",
            "V3009": "escolaridade",
            "pop_w": "pop_14mais",
            **{k + "_w": k for k in flags},
        })
    )

    out["taxa_desocupacao"] = np.where(out["na_forca"] > 0, out["desocupados"] / out["na_forca"], np.nan)
    out["taxa_participacao"] = np.where(out["pop_14mais"] > 0, out["na_forca"] / out["pop_14mais"], np.nan)

    int_cols = ["pop_14mais", "na_forca", "fora_forca", "ocupados", "desocupados",
                "desalento", "subocupacao", "fora_forca_potencial", "fora_forca_fora_potencial"]
    out[int_cols] = np.rint(out[int_cols]).astype("Int64")

    _log(f"  agrega ok | {len(out):,} linhas", t0)
    return out

# ============================================================
# SANITIZE
# ============================================================
def sanitize(df: pd.DataFrame) -> pd.DataFrame:
    for c in ["uf", "sexo", "raca", "escolaridade"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")

    df["escolaridade"] = df["escolaridade"].fillna(0).astype("Int64")
    df["faixa_idade"]  = df["faixa_idade"].astype(str)

    df = df.loc[
        df["uf"].isin(UFS_NE) &
        df["sexo"].isin([1, 2]) &
        (df["raca"].isna() | df["raca"].isin([1, 2, 3, 4, 5, 9])) &
        df["escolaridade"].between(0, 99)
    ].copy()

    int_cols = ["pop_14mais", "na_forca", "fora_forca", "ocupados", "desocupados",
                "desalento", "subocupacao", "fora_forca_potencial", "fora_forca_fora_potencial"]
    df[int_cols] = df[int_cols].apply(pd.to_numeric, errors="coerce").astype("Int64")

    return df

# ============================================================
# UPSERT via COPY (bulk)
# ============================================================
COLS_ORDER = [
    "ano", "tri", "uf", "sexo", "raca", "escolaridade", "faixa_idade",
    "pop_14mais", "na_forca", "fora_forca", "ocupados", "desocupados",
    "desalento", "subocupacao", "fora_forca_potencial", "fora_forca_fora_potencial",
    "taxa_desocupacao", "taxa_participacao",
]

def upsert_bulk(df: pd.DataFrame, dsn: str) -> None:
    """
    1. Cria tabela temporária com o mesmo schema da tabela alvo
    2. COPY (muito mais rápido que INSERT em lote)
    3. INSERT ... ON CONFLICT para merge na tabela real
    Tudo em uma única transação.
    """
    t0 = time.perf_counter()

    df = df[COLS_ORDER].copy()

    # Converte Int64 → object p/ CSV (psycopg2 não entende pd.NA)
    for c in df.select_dtypes("Int64").columns:
        df[c] = df[c].astype(object).where(df[c].notna(), other=None)

    # CSV em memória
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)

    conn = psycopg2.connect(dsn)
    try:
        with conn:
            with conn.cursor() as cur:
                # staging
                cur.execute("""
                    CREATE TEMP TABLE _pnad_stage (LIKE public.pnad_agg INCLUDING DEFAULTS)
                    ON COMMIT DROP;
                """)

                cur.copy_expert(
                    f"COPY _pnad_stage ({', '.join(COLS_ORDER)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')",
                    buf,
                )
                _log(f"  COPY ok | {len(df):,} linhas", t0)

                # upsert atômico
                cur.execute(f"""
                    INSERT INTO public.pnad_agg ({', '.join(COLS_ORDER)}, updated_at)
                    SELECT {', '.join(COLS_ORDER)}, now() FROM _pnad_stage
                    ON CONFLICT (ano, tri, uf, sexo, raca, escolaridade, faixa_idade)
                    DO UPDATE SET
                        pop_14mais               = EXCLUDED.pop_14mais,
                        na_forca                 = EXCLUDED.na_forca,
                        fora_forca               = EXCLUDED.fora_forca,
                        ocupados                 = EXCLUDED.ocupados,
                        desocupados              = EXCLUDED.desocupados,
                        desalento                = EXCLUDED.desalento,
                        subocupacao              = EXCLUDED.subocupacao,
                        fora_forca_potencial     = EXCLUDED.fora_forca_potencial,
                        fora_forca_fora_potencial= EXCLUDED.fora_forca_fora_potencial,
                        taxa_desocupacao         = EXCLUDED.taxa_desocupacao,
                        taxa_participacao        = EXCLUDED.taxa_participacao,
                        updated_at               = now();
                """)
                _log(f"  upsert ok | {cur.rowcount:,} linhas afetadas", t0)
    finally:
        conn.close()

# ============================================================
# PÓS-JOB
# ============================================================
def run_post_job(ano: int, tri: int) -> None:
    subprocess.run(
        [sys.executable, "kpi_email_report.py", "--ano", str(ano), "--tri", str(tri)],
        check=True,
    )

# ============================================================
# MAIN
# ============================================================
def run() -> None:
    paths_all = sorted(ROOT.glob("**/*.txt"))
    if not paths_all:
        raise RuntimeError(f"Nenhum .txt encontrado em {ROOT}")

    selected: list[tuple[int, int, Path]] = []
    for path in paths_all:
        try:
            ano, tri = extrair_ano_tri(path)
        except ValueError:
            continue
        if ano == TARGET_ANO and tri in TARGET_TRIS:
            selected.append((ano, tri, path))

    selected.sort(key=lambda x: x[1])

    if not selected:
        raise RuntimeError(f"Nenhum arquivo para {TARGET_ANO} T{TARGET_TRIS}")

    found_tris = {tri for _, tri, _ in selected}
    missing = sorted(TARGET_TRIS - found_tris)
    if missing:
        _log(f"⚠️  Faltando trimestre(s): {missing}")

    _log(f"✅ {len(selected)} arquivo(s) selecionado(s) | ano={TARGET_ANO} tris={sorted(found_tris)}")

    all_ok = True
    for ano, tri, path in selected:
        _log(f"\n=== {path.name} ({ano}T{tri}) ===")
        t0 = time.perf_counter()
        try:
            df      = ler_pnadc(path, ano, tri)
            df_agg  = agrega(df)
            df_agg  = sanitize(df_agg)
            _log(f"  pronto | {len(df_agg):,} linhas")
            upsert_bulk(df_agg, DATABASE_URL)
        except Exception as e:
            _log(f"❌ Erro em {path.name}: {e}")
            all_ok = False
        _log(f"=== fim {path.name}", t0)

    _log("\nProcessamento concluído.")

    if all_ok:
        tri_ref = max(found_tris)
        _log(f"📨 Pós-job KPI/Email → {TARGET_ANO}T{tri_ref}")
        run_post_job(TARGET_ANO, tri_ref)
    else:
        _log("⚠️  Pós-job NÃO executado (erro em algum arquivo).")


if __name__ == "__main__":
    run()