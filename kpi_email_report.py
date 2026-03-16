"""
kpi_email_report.py  –  Relatório formal PNAD Contínua | Pernambuco
Uso: python kpi_email_report.py --ano 2025 --tri 4
"""

from __future__ import annotations

import argparse
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from sqlalchemy import create_engine, text

DATABASE_URL = os.environ["SUPABASE_DB_URL"]
engine = create_engine(DATABASE_URL, pool_pre_ping=True)

UF_PE = 26

# ============================================================
# FORMATAÇÃO
# ============================================================
def fmt_pct(x: float) -> str:
    return f"{x * 100:.1f}%".replace(".", ",")

def fmt_pp(x_pp: float) -> str:
    sinal = "+" if x_pp >= 0 else ""
    return f"{sinal}{x_pp:.1f} p.p.".replace(".", ",")

def fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")

def fmt_diff_int(d: int) -> str:
    sinal = "+" if d >= 0 else "−"
    return f"{sinal} {fmt_int(abs(d))}"

def prev_period(ano: int, tri: int) -> tuple[int, int]:
    return (ano, tri - 1) if tri > 1 else (ano - 1, 4)

def qlabel(ano: int, tri: int) -> str:
    return f"{tri}º trimestre de {ano}"

def qlabel_short(ano: int, tri: int) -> str:
    return f"{tri}ºT/{ano}"

# ============================================================
# DADOS
# ============================================================
SQL_INDICATORS = """
SELECT
    COALESCE(SUM(na_forca), 0)             AS na_forca,
    COALESCE(SUM(ocupados), 0)             AS ocupados,
    COALESCE(SUM(desocupados), 0)          AS desocupados,
    COALESCE(SUM(subocupacao), 0)          AS subocupacao,
    COALESCE(SUM(desalento), 0)            AS desalento,
    COALESCE(SUM(fora_forca_potencial), 0) AS fora_forca_potencial
FROM public.pnad_agg
WHERE uf = :uf
  AND ano = :ano
  AND tri = :tri
  AND faixa_idade <> 'TOTAL_14+';
"""

def get_indicators(ano: int, tri: int) -> dict:
    with engine.connect() as conn:
        row = conn.execute(text(SQL_INDICATORS), {"uf": UF_PE, "ano": ano, "tri": tri}).mappings().first()
    na_forca    = int(row["na_forca"]    or 0)
    desocupados = int(row["desocupados"] or 0)
    return {
        "ano": ano, "tri": tri,
        "na_forca":             na_forca,
        "ocupados":             int(row["ocupados"]             or 0),
        "desocupados":          desocupados,
        "subocupacao":          int(row["subocupacao"]          or 0),
        "desalento":            int(row["desalento"]            or 0),
        "fora_forca_potencial": int(row["fora_forca_potencial"] or 0),
        "taxa":                 (desocupados / na_forca) if na_forca else 0.0,
    }

def diff(a: dict, b: dict) -> dict:
    keys = ["na_forca", "ocupados", "desocupados", "subocupacao", "desalento", "fora_forca_potencial"]
    return {"taxa_pp": (a["taxa"] - b["taxa"]) * 100, **{k: a[k] - b[k] for k in keys}}

# ============================================================
# HTML
# ============================================================
CSS = """
<style>
  @import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;700&family=Source+Sans+3:wght@300;400;600&display=swap');

  * { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    background: #f0ece4;
    font-family: 'Source Sans 3', Georgia, serif;
    color: #1a1a1a;
  }

  .wrapper {
    max-width: 680px;
    margin: 0 auto;
    background: #faf8f4;
  }

  /* ── CABEÇALHO ── */
  .header {
    background: #1c2b3a;
    padding: 42px 48px 36px;
    border-bottom: 4px solid #b8964e;
  }
  .header-label {
    font-family: 'Source Sans 3', sans-serif;
    font-weight: 600;
    font-size: 10px;
    letter-spacing: .18em;
    text-transform: uppercase;
    color: #8fa8be;
    margin-bottom: 10px;
  }
  .header-title {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 26px;
    font-weight: 700;
    color: #f5f0e8;
    line-height: 1.25;
  }
  .header-sub {
    margin-top: 6px;
    font-size: 13px;
    color: #7a9ab5;
    font-weight: 300;
  }
  .header-divider {
    margin: 22px 0 20px;
    border: none;
    border-top: 1px solid #2e4257;
  }
  .header-meta {
    font-size: 11px;
    color: #5e7d95;
    letter-spacing: .04em;
  }

  /* ── BLOCO DESTAQUE TAXA ── */
  .highlight-block {
    padding: 34px 48px;
    background: #f5f0e8;
    border-bottom: 1px solid #ddd8cc;
  }
  .highlight-label {
    font-size: 10px;
    font-weight: 600;
    letter-spacing: .15em;
    text-transform: uppercase;
    color: #8a7a5e;
    margin-bottom: 8px;
  }
  .highlight-value {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 52px;
    font-weight: 700;
    color: #1c2b3a;
    line-height: 1;
  }
  .highlight-caption {
    margin-top: 8px;
    font-size: 12px;
    color: #8a7a5e;
  }
  .pill-row {
    display: flex;
    gap: 12px;
    margin-top: 24px;
    flex-wrap: wrap;
  }
  .pill {
    flex: 1;
    min-width: 150px;
    background: #ffffff;
    border: 1px solid #ddd8cc;
    border-radius: 6px;
    padding: 12px 14px;
  }
  .pill-label {
    font-size: 10px;
    font-weight: 600;
    letter-spacing: .1em;
    text-transform: uppercase;
    color: #8a7a5e;
    margin-bottom: 5px;
  }
  .pill-value {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 20px;
    font-weight: 700;
    color: #1c2b3a;
  }
  .pill-sub {
    font-size: 11px;
    color: #a89878;
    margin-top: 2px;
  }

  /* ── SEÇÕES ── */
  .section {
    padding: 32px 48px;
    border-bottom: 1px solid #ddd8cc;
  }
  .section-title {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 16px;
    font-weight: 700;
    color: #1c2b3a;
    margin-bottom: 4px;
  }
  .section-sub {
    font-size: 11px;
    color: #8a7a5e;
    margin-bottom: 20px;
    letter-spacing: .03em;
  }

  /* ── TABELA ── */
  table.kpi-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  .kpi-table thead tr {
    border-bottom: 2px solid #1c2b3a;
  }
  .kpi-table th {
    padding: 7px 10px;
    text-align: right;
    font-weight: 600;
    font-size: 10px;
    letter-spacing: .1em;
    text-transform: uppercase;
    color: #5e7d95;
  }
  .kpi-table th:first-child { text-align: left; color: #8a7a5e; }
  .kpi-table td {
    padding: 9px 10px;
    text-align: right;
    border-bottom: 1px solid #ece8df;
    color: #2a2a2a;
  }
  .kpi-table td:first-child {
    text-align: left;
    color: #3a3a3a;
    font-weight: 400;
  }
  .kpi-table tr:last-child td { border-bottom: none; }
  .kpi-table .row-rate td {
    font-weight: 600;
    color: #1c2b3a;
    background: #f0ece4;
  }

  /* variação colorida */
  .up   { color: #b84040; font-weight: 600; }
  .down { color: #2e6e4a; font-weight: 600; }
  .neu  { color: #666;    font-weight: 400; }

  /* ── RODAPÉ ── */
  .footer {
    padding: 28px 48px;
    background: #f0ece4;
  }
  .footer-note {
    font-size: 11px;
    color: #8a7a5e;
    line-height: 1.6;
    border-top: 1px solid #ddd8cc;
    padding-top: 16px;
  }
  .footer-logo {
    font-family: 'Playfair Display', Georgia, serif;
    font-size: 13px;
    color: #1c2b3a;
    font-weight: 700;
    margin-bottom: 12px;
    letter-spacing: .04em;
  }
</style>
"""

def _delta_class(v: float, positive_is_bad: bool = False) -> str:
    if abs(v) < 0.001:
        return "neu"
    if positive_is_bad:
        return "up" if v > 0 else "down"
    return "down" if v > 0 else "up"

def _delta_class_int(v: int, positive_is_bad: bool = False) -> str:
    if v == 0: return "neu"
    if positive_is_bad:
        return "up" if v > 0 else "down"
    return "down" if v > 0 else "up"

def _kpi_row(label: str, val_a, val_b, delta, is_rate=False, positive_delta_bad=True):
    if is_rate:
        sa = fmt_pct(val_a)
        sb = fmt_pct(val_b)
        sd = fmt_pp(delta)
        dc = _delta_class(delta, positive_is_bad=positive_delta_bad)
    else:
        sa = fmt_int(val_a)
        sb = fmt_int(val_b)
        sd = fmt_diff_int(delta)
        dc = _delta_class_int(delta, positive_is_bad=positive_delta_bad)
    row_class = ' class="row-rate"' if is_rate else ""
    return f"""
    <tr{row_class}>
      <td>{label}</td>
      <td>{sa}</td>
      <td>{sb}</td>
      <td><span class="{dc}">{sd}</span></td>
    </tr>"""

def _table(section_title: str, section_sub: str, left_label: str, right_label: str,
           left: dict, right: dict, d: dict) -> str:
    rows = "".join([
        _kpi_row("Taxa de desocupação",                    left["taxa"],             right["taxa"],             d["taxa_pp"],              is_rate=True,  positive_delta_bad=True),
        _kpi_row("Força de trabalho (14+ anos)",           left["na_forca"],          right["na_forca"],         d["na_forca"],             positive_delta_bad=False),
        _kpi_row("Pessoas ocupadas",                       left["ocupados"],          right["ocupados"],         d["ocupados"],             positive_delta_bad=False),
        _kpi_row("Pessoas desocupadas",                    left["desocupados"],       right["desocupados"],      d["desocupados"],          positive_delta_bad=True),
        _kpi_row("Subocupados por insuf. de horas",        left["subocupacao"],       right["subocupacao"],      d["subocupacao"],          positive_delta_bad=True),
        _kpi_row("Trabalhadores desalentados",             left["desalento"],         right["desalento"],        d["desalento"],            positive_delta_bad=True),
        _kpi_row("Força de trabalho potencial",            left["fora_forca_potencial"], right["fora_forca_potencial"], d["fora_forca_potencial"], positive_delta_bad=True),
    ])
    return f"""
    <div class="section">
      <div class="section-title">{section_title}</div>
      <div class="section-sub">{section_sub}</div>
      <table class="kpi-table">
        <thead>
          <tr>
            <th>Indicador</th>
            <th>{left_label}</th>
            <th>{right_label}</th>
            <th>Variação</th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>"""

def build_email_html(ano: int, tri: int) -> str:
    atual = get_indicators(ano, tri)
    ano_prev, tri_prev = prev_period(ano, tri)
    anterior    = get_indicators(ano_prev, tri_prev)
    mesmo_yoy   = get_indicators(ano - 1, tri)
    base_3anos  = get_indicators(ano - 3, tri)
    base_2023t1 = get_indicators(2023, 1)

    d_qoq   = diff(atual, anterior)
    d_yoy   = diff(atual, mesmo_yoy)
    d_3anos = diff(atual, base_3anos)
    d_2023  = diff(atual, base_2023t1)

    def pill(label: str, pp: float, ref: str) -> str:
        dc = _delta_class(pp, positive_is_bad=True)
        return f"""
        <div class="pill">
          <div class="pill-label">{label}</div>
          <div class="pill-value"><span class="{dc}">{fmt_pp(pp)}</span></div>
          <div class="pill-sub">Ref.: {ref}</div>
        </div>"""

    pills = pill("Var. trimestral", d_qoq["taxa_pp"],   qlabel_short(ano_prev, tri_prev)) + \
            pill(f"Var. anual",      d_yoy["taxa_pp"],   qlabel_short(ano - 1, tri))      + \
            pill("Vs. 2023T1",       d_2023["taxa_pp"],  qlabel_short(2023, 1))

    from datetime import date
    today = date.today().strftime("%d/%m/%Y")

    html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  {CSS}
</head>
<body>
<div class="wrapper">

  <!-- CABEÇALHO -->
  <div class="header">
    <div class="header-label">Relatório Institucional — Emitido em {today}</div>
    <div class="header-title">PNAD Contínua<br>{tri}º Trimestre de {ano}</div>
    <div class="header-sub">Estado de Pernambuco · Indicadores do Mercado de Trabalho</div>
    <hr class="header-divider">
    <div class="header-meta">
      Fonte: Instituto Brasileiro de Geografia e Estatística (IBGE) &nbsp;|&nbsp;
      Pesquisa Nacional por Amostra de Domicílios Contínua &nbsp;|&nbsp;
      UF 26 — Pernambuco
    </div>
  </div>

  <!-- DESTAQUE: TAXA ATUAL -->
  <div class="highlight-block">
    <div class="highlight-label">Taxa de Desocupação — {qlabel(ano, tri)}</div>
    <div class="highlight-value">{fmt_pct(atual["taxa"])}</div>
    <div class="highlight-caption">
      Força de trabalho: {fmt_int(atual["na_forca"])} pessoas &nbsp;·&nbsp;
      Desocupados: {fmt_int(atual["desocupados"])} pessoas
    </div>
    <div class="pill-row">{pills}</div>
  </div>

  <!-- TABELA: VARIAÇÃO TRIMESTRAL -->
  {_table(
      "Variação Trimestral",
      f"Comparativo entre {qlabel(ano_prev, tri_prev)} e {qlabel(ano, tri)}",
      qlabel_short(ano_prev, tri_prev),
      qlabel_short(ano, tri),
      anterior, atual, d_qoq
  )}

  <!-- TABELA: VARIAÇÃO ANUAL -->
  {_table(
      "Variação Anual",
      f"Comparativo entre o {qlabel(ano - 1, tri)} e o {qlabel(ano, tri)}",
      qlabel_short(ano - 1, tri),
      qlabel_short(ano, tri),
      mesmo_yoy, atual, d_yoy
  )}

  <!-- TABELA: HISTÓRICO 3 ANOS -->
  {_table(
      "Perspectiva Histórica — 3 Anos",
      f"Evolução dos indicadores: {qlabel(ano - 3, tri)} a {qlabel(ano, tri)}",
      qlabel_short(ano - 3, tri),
      qlabel_short(ano, tri),
      base_3anos, atual, d_3anos
  )}

  <!-- RODAPÉ -->
  <div class="footer">
    <div class="footer-logo">Análise de Mercado de Trabalho · Pernambuco</div>
    <div class="footer-note">
      <b>Metodologia:</b> Indicadores calculados a partir dos microdados da PNAD Contínua,
      restringidos à população de 14 anos ou mais residente no estado de Pernambuco (UF = 26).
      A taxa de desocupação é calculada como a razão entre o total de pessoas desocupadas e o
      total na força de trabalho. Os valores populacionais são estimativas ponderadas pelo peso
      amostral divulgado pelo IBGE. Linha <em>TOTAL_14+</em> excluída da agregação para evitar
      dupla contagem. Variações em pontos percentuais (p.p.): diferença aritmética entre taxas.
      <br><br>
      Este relatório foi gerado automaticamente a partir da base de dados interna (Supabase).
      Em caso de divergências, consulte os microdados oficiais disponíveis no portal do IBGE.
    </div>
  </div>

</div>
</body>
</html>"""
    return html


# ============================================================
# ENVIO
# ============================================================
def send_email(subject: str, html_body: str) -> None:
    EMAIL_USER = os.environ["EMAIL_USER"]
    EMAIL_PASS = os.environ["EMAIL_PASS"]
    EMAIL_TO   = os.environ["EMAIL_TO"]

    msg = MIMEMultipart("alternative")
    msg["From"]    = EMAIL_USER
    msg["To"]      = EMAIL_TO
    msg["Subject"] = subject

    msg.attach(MIMEText(
        "Este relatório requer um cliente de e-mail com suporte a HTML.",
        "plain", "utf-8"
    ))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as srv:
        srv.starttls()
        srv.login(EMAIL_USER, EMAIL_PASS)
        srv.send_message(msg)

    print("✅ E-mail enviado com sucesso.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ano", type=int, required=True)
    parser.add_argument("--tri", type=int, required=True)
    args = parser.parse_args()

    html    = build_email_html(args.ano, args.tri)
    subject = (
        f"PNAD Contínua — {args.tri}º Trimestre de {args.ano} | "
        f"Indicadores do Mercado de Trabalho · Pernambuco"
    )
    send_email(subject, html)


if __name__ == "__main__":
    main()