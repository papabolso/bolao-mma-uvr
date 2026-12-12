"""
Dana White's Contender Series — Bolão UVR
Streamlit + Supabase
"""
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from datetime import datetime, timedelta
from supabase import create_client, Client

# ──────────────────────────────────────────────
# PAGE CONFIG
# ──────────────────────────────────────────────
st.set_page_config(
    page_title="DWCS · Bolão UVR",
    page_icon="🏆",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# ──────────────────────────────────────────────
# SUPABASE
# ──────────────────────────────────────────────
@st.cache_resource
def get_client() -> Client:
    return create_client(
        st.secrets["supabase"]["url"],
        st.secrets["supabase"]["key"],
    )

sb = get_client()

@st.cache_data(ttl=30)
def load_lutas() -> pd.DataFrame:
    res = sb.table("lutas").select("*").order("ordem").execute()
    df = pd.DataFrame(res.data or [])
    if df.empty:
        df = pd.DataFrame(columns=["id","lutador_1","lutador_2","tipo","ordem",
                                   "foto_1","foto_2","band_1","band_2","rec_1","rec_2",
                                   "hist_1","hist_2","nasc_1","nasc_2"])
    if "foto_1" not in df.columns: df["foto_1"] = ""
    if "foto_2" not in df.columns: df["foto_2"] = ""
    if "band_1" not in df.columns: df["band_1"] = ""
    if "band_2" not in df.columns: df["band_2"] = ""
    # cartel (V-D-E) vindo da ESPN; banco sem a migração continua funcionando
    if "rec_1" not in df.columns: df["rec_1"] = ""
    if "rec_2" not in df.columns: df["rec_2"] = ""
    # últimas lutas (JSON) vindas da ESPN, idem
    if "hist_1" not in df.columns: df["hist_1"] = ""
    if "hist_2" not in df.columns: df["hist_2"] = ""
    # data de nascimento (AAAA-MM-DD) vinda da ESPN, idem
    if "nasc_1" not in df.columns: df["nasc_1"] = ""
    if "nasc_2" not in df.columns: df["nasc_2"] = ""
    return df

@st.cache_data(ttl=30)
def load_palpites() -> pd.DataFrame:
    res = sb.table("palpites").select("*").order("luta_id").execute()
    df = pd.DataFrame(res.data or [])
    if df.empty:
        df = pd.DataFrame(columns=["nome","luta_id","palpite","fotn_1","fotn_2","potn_1","potn_2"])
    return df

@st.cache_data(ttl=30)
def load_resultados() -> pd.DataFrame:
    res = sb.table("resultados").select("*").order("luta_id").execute()
    df = pd.DataFrame(res.data or [])
    if df.empty:
        df = pd.DataFrame(columns=["luta_id","vencedor_real","pontos"])
    return df

@st.cache_data(ttl=30)
def load_config() -> dict:
    res = sb.table("config").select("*").eq("id", 1).execute()
    if res.data and len(res.data) > 0:
        return res.data[0]
    return {}

def invalidate_cache():
    load_lutas.clear()
    load_palpites.clear()
    load_resultados.clear()
    load_config.clear()

# ──────────────────────────────────────────────
# RESULTADOS AUTOMÁTICOS DA ESPN
# Sem servidor extra: quem estiver com o site aberto dispara a consulta, no
# máximo 1x por minuto (cache compartilhado entre todos os visitantes).
# Só preenche luta SEM resultado; o que o admin marcou à mão nunca é trocado.
# ──────────────────────────────────────────────
def _espn_get(u):
    import json, urllib.request
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))

def _norm_nome(n) -> str:
    """Compara nomes sem acento/caixa/espaço extra (José == JOSE)."""
    import unicodedata
    s = unicodedata.normalize("NFKD", str(n or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.upper().split())

@st.cache_data(ttl=3600 * 24, show_spinner=False)
def _espn_nome_atleta(ref: str) -> str:
    """Nome não muda: cache de um dia, a sincronização não refaz essas chamadas."""
    return _espn_get(ref).get("fullName", "")

@st.cache_data(ttl=60, show_spinner=False)
def espn_resultados(evid: str) -> list:
    """Lutas ENCERRADAS do evento: [{"nomes": (n1, n2), "vencedor": nome | ""}].
    vencedor "" = acabou sem vencedor (empate / no contest)."""
    from concurrent.futures import ThreadPoolExecutor
    base = f"https://sports.core.api.espn.com/v2/sports/mma/leagues/ufc/events/{evid}"
    comps_ref = _espn_get(base).get("competitions", [])

    def _uma(cref):
        comp = _espn_get(cref["$ref"]) if "$ref" in cref else cref
        st_ = comp.get("status") or {}
        if "$ref" in st_:
            st_ = _espn_get(st_["$ref"])
        if not (st_.get("type") or {}).get("completed"):
            return None
        cs = comp.get("competitors", [])[:2]
        if len(cs) < 2:
            return None
        nomes = []
        for c in cs:
            a = c.get("athlete") or {}
            nomes.append(a.get("fullName") or (_espn_nome_atleta(a["$ref"]) if "$ref" in a else ""))
        venc = next((nomes[i] for i, c in enumerate(cs) if c.get("winner")), "")
        return {"nomes": tuple(nomes), "vencedor": venc}

    with ThreadPoolExecutor(max_workers=8) as ex:
        return [r for r in ex.map(_uma, comps_ref) if r]

def sincronizar_espn(forcar: bool = False) -> dict:
    """Grava no banco os resultados novos da ESPN. Devolve um resumo pro Admin."""
    cfg = load_config()
    evid = str(cfg.get("espn_evento") or "").strip()
    if not evid or (not forcar and cfg.get("espn_auto") is False):
        return {"ok": False, "msg": "desligado"}
    if forcar:
        espn_resultados.clear()
    try:
        encerradas = espn_resultados(evid)
    except Exception as e:
        return {"ok": False, "msg": f"ESPN indisponível: {e}"}

    lutas, res = load_lutas(), load_resultados()
    ja = set()
    if not res.empty:
        v = res["vencedor_real"].astype(str).str.strip().str.upper()
        ja = set(res.loc[~v.isin(["", "SELECIONE", "NONE", "NAN"]), "luta_id"].astype(int))

    casados = casar_espn(lutas, encerradas, bool(cfg.get("f2_especial", False)))
    novos = [{"luta_id": lid, "vencedor_real": venc, "pontos": peso}
             for lid, (venc, peso) in casados.items() if lid not in ja]

    if novos:
        sb.table("resultados").upsert(novos).execute()
        load_resultados.clear()
    return {"ok": True, "msg": f"{len(encerradas)} encerrada(s) na ESPN · {len(novos)} resultado(s) novo(s)",
            "novos": novos}

def casar_espn(lutas: pd.DataFrame, encerradas: list, f2_esp: bool) -> dict:
    """{luta_id: (vencedor com o nome do banco, peso)} pra cada luta do card que a ESPN já encerrou."""
    out = {}
    for _, lt in lutas.iterrows():
        lid = int(lt["id"])
        l1, l2 = str(lt["lutador_1"]).strip(), str(lt["lutador_2"]).strip()
        n1, n2 = _norm_nome(l1), _norm_nome(l2)
        for r in encerradas:
            ne = {_norm_nome(x) for x in r["nomes"]}
            if not ({n1, n2} & ne):
                continue
            # luta achada por pelo menos um nome; o vencedor é traduzido pro nome do banco
            nv = _norm_nome(r["vencedor"])
            if not nv:
                venc = "Empate"
            elif nv == n1:
                venc = l1
            elif nv == n2:
                venc = l2
            elif n1 in ne:          # vencedor é o outro lado, com nome escrito diferente
                venc = l2
            elif n2 in ne:
                venc = l1
            else:
                break
            tipo = str(lt.get("tipo", "")).strip().upper()
            peso = 2 if tipo == "F1" else (2 if (tipo == "F2" and f2_esp) else 1)
            out[lid] = (venc, peso)
            break
    return out

def fmt_cartel(rec) -> str:
    """'4-1-0' -> '4-1'; '4-1-2' fica igual. Empate só aparece se houver."""
    import re
    partes = re.findall(r"\d+", str(rec or ""))
    if len(partes) < 2:
        return ""
    if len(partes) >= 3 and int(partes[2]) > 0:
        return "-".join(partes[:3])
    return "-".join(partes[:2])

def fmt_idade(nasc) -> str:
    """'1988-09-29' (ou com hora) -> '38 anos'. Calculada hoje, então nunca envelhece no banco."""
    from datetime import date
    try:
        a, m, d = (int(x) for x in str(nasc or "")[:10].split("-"))
        hoje = date.today()
        anos = hoje.year - a - ((hoje.month, hoje.day) < (m, d))
        return f"{anos} anos" if 15 < anos < 70 else ""
    except Exception:
        return ""

def info_lutador(rec, nasc) -> str:
    """Linha de baixo do nome no card: '28-4 · 38 anos' (o que tiver)."""
    return " · ".join(x for x in (fmt_cartel(rec), fmt_idade(nasc)) if x)

def parse_hist(txt) -> list:
    """hist_1/hist_2 do banco (JSON) -> lista de lutas. Qualquer lixo vira []."""
    import json
    try:
        val = json.loads(txt) if txt else []
        return [h for h in val if isinstance(h, dict) and h.get("r")] if isinstance(val, list) else []
    except Exception:
        return []

# ──────────────────────────────────────────────
# TEMAS — paletas selecionáveis no Admin
# ──────────────────────────────────────────────
HERO_NOCHE = r"""<style>
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;500;700&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
body{background:transparent;overflow:hidden}
.wrap{position:relative;width:100%;height:470px;font-family:'Oswald',sans-serif}
.art{position:absolute;inset:0;width:100%;height:100%}
.ros{position:absolute;top:52%;left:50%;width:330px;height:330px;
     transform:translate(-50%,-50%);opacity:.22;pointer-events:none}
.stain{position:absolute;inset:0;pointer-events:none;background:url(data:image/jpeg;base64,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) center/cover no-repeat;mix-blend-mode:overlay;opacity:.45;clip-path:polygon(30px 0,calc(100% - 30px) 0,100% 30px,100% calc(100% - 30px),calc(100% - 30px) 100%,30px 100%,0 calc(100% - 30px),0 30px)}
.grain{position:absolute;inset:0;pointer-events:none;background:url(data:image/jpeg;base64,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) center/cover no-repeat;mix-blend-mode:screen;opacity:.80;clip-path:polygon(30px 0,calc(100% - 30px) 0,100% 30px,100% calc(100% - 30px),calc(100% - 30px) 100%,30px 100%,0 calc(100% - 30px),0 30px)}
.txt{position:absolute;inset:0;display:flex;flex-direction:column;
     align-items:center;justify-content:center;text-align:center;padding:0 56px}

.banner{display:inline-flex;align-items:center;gap:1.1em;
  background:linear-gradient(180deg,#FBF1DC,#E8D5AE);
  color:#1A1008;font-family:'Anton',sans-serif;font-size:15px;letter-spacing:.30em;
  padding:7px 30px;border-top:3px solid #E8A33D;border-bottom:3px solid #E8A33D;
  box-shadow:0 4px 18px rgba(0,0,0,.6);text-transform:uppercase}
.banner i{font-style:normal;color:#B3323C;font-size:1.15em;line-height:0}

h1{font-family:'Anton',sans-serif;font-size:78px;line-height:.86;margin-top:20px;
   color:#F7EAD0;letter-spacing:.01em;text-transform:uppercase;
   -webkit-text-stroke:5px #1A1008;paint-order:stroke fill;
   text-shadow:0 8px 0 rgba(26,16,8,.92),0 16px 30px rgba(0,0,0,.8)}
h1 em{font-style:normal;color:#E8A33D;display:block;font-size:.62em;margin-top:2px;
      -webkit-text-stroke:5px #1A1008;paint-order:stroke fill}

.rule{width:220px;height:4px;margin:18px 0 10px;
  background:linear-gradient(90deg,#1B5E4A 0 33.3%,#F2E2C2 33.3% 66.6%,#B3323C 66.6%);
  box-shadow:0 2px 6px rgba(0,0,0,.7)}
.sub{font-size:13px;letter-spacing:.44em;color:#EFDCB8;text-transform:uppercase;font-weight:500;
     text-shadow:0 2px 8px rgba(0,0,0,.9)}
.tag{margin-top:8px;font-size:11.5px;letter-spacing:.34em;color:#C9A87C;
     font-style:italic;text-transform:uppercase}
.badge{margin-top:20px;display:inline-block;
  background:linear-gradient(180deg,#FBF1DC,#E8D5AE);color:#1A1008;
  font-family:'Anton',sans-serif;font-size:12px;letter-spacing:.28em;
  padding:7px 24px;border:2px solid #E8A33D;text-transform:uppercase;
  box-shadow:0 4px 16px rgba(0,0,0,.6)}

@media(max-width:640px){
  h1{font-size:52px;-webkit-text-stroke:4px #1A1008}
  h1 em{-webkit-text-stroke:4px #1A1008}
  .ros{width:250px;height:250px}
  .txt{padding:0 46px}
  .banner{font-size:12px;padding:6px 20px}
}
</style>
<div class="wrap">
  <svg class="art" viewBox="0 0 820 470" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
<defs>
  <pattern id="serV" width="36" height="36" patternUnits="userSpaceOnUse">
      <rect width="36" height="36" fill="#1B5E4A"/>
      <path d="M18,2 L26,18 L18,34 L10,18 Z" fill="none" stroke="#F2E2C2" stroke-width="1.6" opacity=".55"/>
      <path d="M18,11 L22,18 L18,25 L14,18 Z" fill="#E8A33D" opacity=".70"/>
      <circle cx="0"  cy="18" r="2.4" fill="#F2E2C2" opacity=".45"/>
      <circle cx="36" cy="18" r="2.4" fill="#F2E2C2" opacity=".45"/>
      <path d="M18,0 l2,4 l-4,0 Z"  fill="#F2E2C2" opacity=".35"/>
      <path d="M18,36 l2,-4 l-4,0 Z" fill="#F2E2C2" opacity=".35"/>
    </pattern>
  <pattern id="serR" width="36" height="36" patternUnits="userSpaceOnUse">
      <rect width="36" height="36" fill="#B3323C"/>
      <path d="M18,2 L26,18 L18,34 L10,18 Z" fill="none" stroke="#F2E2C2" stroke-width="1.6" opacity=".55"/>
      <path d="M18,11 L22,18 L18,25 L14,18 Z" fill="#E8A33D" opacity=".70"/>
      <circle cx="0"  cy="18" r="2.4" fill="#F2E2C2" opacity=".45"/>
      <circle cx="36" cy="18" r="2.4" fill="#F2E2C2" opacity=".45"/>
      <path d="M18,0 l2,4 l-4,0 Z"  fill="#F2E2C2" opacity=".35"/>
      <path d="M18,36 l2,-4 l-4,0 Z" fill="#F2E2C2" opacity=".35"/>
    </pattern>
  <pattern id="greca" width="40" height="20" patternUnits="userSpaceOnUse">
      <rect width="40" height="20" fill="#1A1008"/>
      <path d="M0,18 L0,4 L28,4 L28,10 L10,10 L10,14 L22,14 L22,18 Z M32,4 L36,4 L36,18 L32,18 Z" fill="#E8A33D" opacity=".85"/>
    </pattern>
  <linearGradient id="sunset" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#2A1A0C"/>
    <stop offset="42%"  stop-color="#160E07"/>
    <stop offset="78%"  stop-color="#8A3F16"/>
    <stop offset="100%" stop-color="#D9743B"/>
  </linearGradient>
  <linearGradient id="ouro" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#F7D98A"/>
    <stop offset="45%"  stop-color="#E8A33D"/>
    <stop offset="100%" stop-color="#8F5E14"/>
  </linearGradient>
  <radialGradient id="sol" cx="50%" cy="88%" r="62%">
    <stop offset="0%"   stop-color="#F5B44C" stop-opacity=".55"/>
    <stop offset="55%"  stop-color="#C25A22" stop-opacity=".22"/>
    <stop offset="100%" stop-color="#000000" stop-opacity="0"/>
  </radialGradient>
  <clipPath id="metadeDir"><rect x="410" y="0" width="410" height="470"/></clipPath>
  </defs>
<!-- faixa serape externa -->
<path d="M34,0 L786,0 L820,34 L820,436 L786,470 L34,470 L0,436 L0,34 Z" fill="url(#serV)"/>
<g clip-path="url(#metadeDir)"><path d="M34,0 L786,0 L820,34 L820,436 L786,470 L34,470 L0,436 L0,34 Z" fill="url(#serR)"/></g>
<!-- greca dourada -->
<path d="M39,13 L781,13 L807,39 L807,431 L781,457 L39,457 L13,431 L13,39 Z" fill="url(#greca)"/>
<!-- fio de ouro -->
<path d="M52,30 L768,30 L790,52 L790,418 L768,440 L52,440 L30,418 L30,52 Z" fill="none" stroke="url(#ouro)" stroke-width="3.5"/>
<!-- painel interno -->
<path d="M53,33 L767,33 L787,53 L787,417 L767,437 L53,437 L33,417 L33,53 Z" fill="url(#sunset)"/>
<path d="M53,33 L767,33 L787,53 L787,417 L767,437 L53,437 L33,417 L33,53 Z" fill="url(#sol)"/>
<!-- mesa/butte do deserto -->
<g opacity=".40">
  <path d="M300,430 L318,300 L352,300 L366,430 Z" fill="#7A3312"/>
  <path d="M430,430 L448,268 L500,268 L516,430 Z" fill="#8E3D16"/>
  <path d="M540,430 L554,312 L580,312 L592,430 Z" fill="#6E2C10"/>
</g>
</svg>
  <svg class="ros" viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg"><path d="M200,200 L348.0,200.0 Q383.4,224.1 343.0,238.3 Z" fill="#B3323C"/>
<path d="M200,200 L343.0,238.3 Q370.9,270.8 328.2,274.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L328.2,274.0 Q346.8,312.6 304.7,304.7 Z" fill="#B3323C"/>
<path d="M200,200 L304.7,304.7 Q312.6,346.8 274.0,328.2 Z" fill="#1B5E4A"/>
<path d="M200,200 L274.0,328.2 Q270.8,370.9 238.3,343.0 Z" fill="#B3323C"/>
<path d="M200,200 L238.3,343.0 Q224.1,383.4 200.0,348.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L200.0,348.0 Q175.9,383.4 161.7,343.0 Z" fill="#B3323C"/>
<path d="M200,200 L161.7,343.0 Q129.2,370.9 126.0,328.2 Z" fill="#1B5E4A"/>
<path d="M200,200 L126.0,328.2 Q87.4,346.8 95.3,304.7 Z" fill="#B3323C"/>
<path d="M200,200 L95.3,304.7 Q53.2,312.6 71.8,274.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L71.8,274.0 Q29.1,270.8 57.0,238.3 Z" fill="#B3323C"/>
<path d="M200,200 L57.0,238.3 Q16.6,224.1 52.0,200.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L52.0,200.0 Q16.6,175.9 57.0,161.7 Z" fill="#B3323C"/>
<path d="M200,200 L57.0,161.7 Q29.1,129.2 71.8,126.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L71.8,126.0 Q53.2,87.4 95.3,95.3 Z" fill="#B3323C"/>
<path d="M200,200 L95.3,95.3 Q87.4,53.2 126.0,71.8 Z" fill="#1B5E4A"/>
<path d="M200,200 L126.0,71.8 Q129.2,29.1 161.7,57.0 Z" fill="#B3323C"/>
<path d="M200,200 L161.7,57.0 Q175.9,16.6 200.0,52.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L200.0,52.0 Q224.1,16.6 238.3,57.0 Z" fill="#B3323C"/>
<path d="M200,200 L238.3,57.0 Q270.8,29.1 274.0,71.8 Z" fill="#1B5E4A"/>
<path d="M200,200 L274.0,71.8 Q312.6,53.2 304.7,95.3 Z" fill="#B3323C"/>
<path d="M200,200 L304.7,95.3 Q346.8,87.4 328.2,126.0 Z" fill="#1B5E4A"/>
<path d="M200,200 L328.2,126.0 Q370.9,129.2 343.0,161.7 Z" fill="#B3323C"/>
<path d="M200,200 L343.0,161.7 Q383.4,175.9 348.0,200.0 Z" fill="#1B5E4A"/>
<circle cx="200" cy="200" r="144.3" fill="#F2E2C2"/>
<circle cx="329.5" cy="200.0" r="5.5" fill="#B3323C"/>
<circle cx="323.2" cy="240.0" r="5.5" fill="#B3323C"/>
<circle cx="304.8" cy="276.1" r="5.5" fill="#B3323C"/>
<circle cx="276.1" cy="304.8" r="5.5" fill="#B3323C"/>
<circle cx="240.0" cy="323.2" r="5.5" fill="#B3323C"/>
<circle cx="200.0" cy="329.5" r="5.5" fill="#B3323C"/>
<circle cx="160.0" cy="323.2" r="5.5" fill="#B3323C"/>
<circle cx="123.9" cy="304.8" r="5.5" fill="#B3323C"/>
<circle cx="95.2" cy="276.1" r="5.5" fill="#B3323C"/>
<circle cx="76.8" cy="240.0" r="5.5" fill="#B3323C"/>
<circle cx="70.5" cy="200.0" r="5.5" fill="#B3323C"/>
<circle cx="76.8" cy="160.0" r="5.5" fill="#B3323C"/>
<circle cx="95.2" cy="123.9" r="5.5" fill="#B3323C"/>
<circle cx="123.9" cy="95.2" r="5.5" fill="#B3323C"/>
<circle cx="160.0" cy="76.8" r="5.5" fill="#B3323C"/>
<circle cx="200.0" cy="70.5" r="5.5" fill="#B3323C"/>
<circle cx="240.0" cy="76.8" r="5.5" fill="#B3323C"/>
<circle cx="276.1" cy="95.2" r="5.5" fill="#B3323C"/>
<circle cx="304.8" cy="123.9" r="5.5" fill="#B3323C"/>
<circle cx="323.2" cy="160.0" r="5.5" fill="#B3323C"/>
<circle cx="200" cy="200" r="114.7" fill="#1B5E4A"/>
<path d="M311.0,200.0 L272.1,183.4 L255.5,200.0 L272.1,216.6 Z" fill="#E8A33D"/>
<path d="M296.1,255.5 L270.8,221.6 L248.1,227.8 L254.1,250.5 Z" fill="#E8A33D"/>
<path d="M255.5,296.1 L250.5,254.1 L227.8,248.1 L221.6,270.8 Z" fill="#E8A33D"/>
<path d="M200.0,311.0 L216.6,272.1 L200.0,255.5 L183.4,272.1 Z" fill="#E8A33D"/>
<path d="M144.5,296.1 L178.4,270.8 L172.2,248.1 L149.5,254.1 Z" fill="#E8A33D"/>
<path d="M103.9,255.5 L145.9,250.5 L151.9,227.8 L129.2,221.6 Z" fill="#E8A33D"/>
<path d="M89.0,200.0 L127.9,216.6 L144.5,200.0 L127.9,183.4 Z" fill="#E8A33D"/>
<path d="M103.9,144.5 L129.2,178.4 L151.9,172.2 L145.9,149.5 Z" fill="#E8A33D"/>
<path d="M144.5,103.9 L149.5,145.9 L172.2,151.9 L178.4,129.2 Z" fill="#E8A33D"/>
<path d="M200.0,89.0 L183.4,127.9 L200.0,144.5 L216.6,127.9 Z" fill="#E8A33D"/>
<path d="M255.5,103.9 L221.6,129.2 L227.8,151.9 L250.5,145.9 Z" fill="#E8A33D"/>
<path d="M296.1,144.5 L254.1,149.5 L248.1,172.2 L270.8,178.4 Z" fill="#E8A33D"/>
<circle cx="200" cy="200" r="55.5" fill="#F2E2C2"/>
<circle cx="200" cy="200" r="44.4" fill="#B3323C"/>
<circle cx="225.9" cy="200.0" r="13.9" fill="#F2E2C2"/>
<circle cx="218.3" cy="218.3" r="13.9" fill="#F2E2C2"/>
<circle cx="200.0" cy="225.9" r="13.9" fill="#F2E2C2"/>
<circle cx="181.7" cy="218.3" r="13.9" fill="#F2E2C2"/>
<circle cx="174.1" cy="200.0" r="13.9" fill="#F2E2C2"/>
<circle cx="181.7" cy="181.7" r="13.9" fill="#F2E2C2"/>
<circle cx="200.0" cy="174.1" r="13.9" fill="#F2E2C2"/>
<circle cx="218.3" cy="181.7" r="13.9" fill="#F2E2C2"/>
<circle cx="200" cy="200" r="18.5" fill="#E8A33D"/></svg>
  <div class="stain"></div>
  <div class="grain"></div>
  <div class="txt">
    <div class="banner"><i>&#10035;</i>La Pelea<i>&#10035;</i></div>
    <h1>Noche<em>UFC</em></h1>
    <div class="rule"></div>
    <div class="sub">Bol&atilde;o UVR</div>
    <div class="tag">Viva la pelea</div>
    <div class="badge">Edici&oacute;n Especial</div>
  </div>
</div>"""

HERO_NUMBERED = r"""<style>
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;500;600;700&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
body{background:transparent;overflow:hidden}
.wrap{position:relative;width:100%;height:470px;font-family:'Oswald',sans-serif}
.art{position:absolute;inset:0;width:100%;height:100%}
.med{position:absolute;top:49%;left:50%;width:412px;height:412px;
     transform:translate(-50%,-50%);opacity:.24;pointer-events:none}
.txt{position:absolute;inset:0;display:flex;flex-direction:column;
     align-items:center;justify-content:center;text-align:center;padding:0 60px}
.banner{display:inline-flex;align-items:center;gap:1.05em;
  font-family:'Anton',sans-serif;font-size:13.5px;letter-spacing:.40em;
  text-transform:uppercase;padding:6px 26px;
  color:#1A1408;background:linear-gradient(180deg,#FFF6D0,#E0BC46 60%,#C9A32E);
  border-top:2px solid #FFF6D0;border-bottom:2px solid #8A6A14;
  box-shadow:0 5px 22px rgba(0,0,0,.75)}
.banner i{font-style:normal;color:#8A1010;font-size:.95em;line-height:0}
h1{font-family:'Anton',sans-serif;font-size:84px;line-height:.84;margin-top:22px;
   letter-spacing:.012em;text-transform:uppercase;
   background:linear-gradient(180deg,#FFFBE8 0%,#F7DC78 30%,#D4AF37 56%,#9C7A1E 82%,#F0CE62 100%);
   -webkit-background-clip:text;background-clip:text;color:transparent;
   filter:drop-shadow(0 3px 0 #120E05) drop-shadow(0 5px 0 rgba(10,8,3,.9))
          drop-shadow(0 16px 30px rgba(0,0,0,.95))}
h1 em{font-style:normal;display:block;font-size:.70em;margin-top:4px;letter-spacing:.05em}
.rule{position:relative;width:300px;height:0;margin:24px 0 16px}
.rule::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;
  background:linear-gradient(90deg,transparent,#8A6A14 12%,#F4D45C 50%,#8A6A14 88%,transparent)}
.rule::after{content:"";position:absolute;top:-4px;left:50%;width:10px;height:10px;
  transform:translateX(-50%) rotate(45deg);
  background:linear-gradient(135deg,#FFF6D0,#C9A32E);box-shadow:0 0 12px rgba(244,212,92,.6)}
.sub{font-size:12.5px;letter-spacing:.46em;color:#F2E2B0;text-transform:uppercase;
     font-weight:600;text-shadow:0 2px 10px rgba(0,0,0,.95)}
.tag{margin-top:9px;font-size:11px;letter-spacing:.34em;color:#C2A868;
     font-style:italic;text-transform:uppercase}
.badge{margin-top:22px;display:inline-block;font-family:'Anton',sans-serif;
  font-size:11.5px;letter-spacing:.30em;text-transform:uppercase;padding:7px 26px;
  color:#1A1408;background:linear-gradient(180deg,#FFF6D0,#D4AF37);
  border:2px solid #8A6A14;box-shadow:0 5px 20px rgba(0,0,0,.7),inset 0 1px 0 #FFFBE8}
@media(max-width:640px){
  h1{font-size:54px}
  .med{width:300px;height:300px}
  .txt{padding:0 42px}
  .banner{font-size:11px;letter-spacing:.30em;padding:5px 18px}
  .rule{width:220px}
  .sub{font-size:11px;letter-spacing:.34em}
}
</style>
<div class="wrap">
<svg class="art" viewBox="0 0 820 470" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
<defs>
  <linearGradient id="nFundo" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#14110A"/>
    <stop offset="46%"  stop-color="#090704"/>
    <stop offset="100%" stop-color="#000000"/>
  </linearGradient>
  <radialGradient id="nBloom" cx="50%" cy="44%" r="64%">
    <stop offset="0%"   stop-color="#D4AF37" stop-opacity=".30"/>
    <stop offset="48%"  stop-color="#8A6A14" stop-opacity=".10"/>
    <stop offset="100%" stop-color="#000000" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="nOuro" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#FFF6D0"/>
    <stop offset="26%"  stop-color="#F4D45C"/>
    <stop offset="52%"  stop-color="#D4AF37"/>
    <stop offset="74%"  stop-color="#8A6A14"/>
    <stop offset="100%" stop-color="#F0CE62"/>
  </linearGradient>
  <linearGradient id="nOuroH" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0%"   stop-color="#8A6A14"/>
    <stop offset="18%"  stop-color="#F4D45C"/>
    <stop offset="38%"  stop-color="#9C7A1E"/>
    <stop offset="58%"  stop-color="#FFF6D0"/>
    <stop offset="78%"  stop-color="#9C7A1E"/>
    <stop offset="100%" stop-color="#D4AF37"/>
  </linearGradient>
  <filter id="nGrao" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves="3" seed="7" result="n"/>
    <feColorMatrix in="n" type="saturate" values="0"/>
    <feComponentTransfer><feFuncA type="linear" slope=".30" intercept="0"/></feComponentTransfer>
  </filter>
  <filter id="nSuave"><feGaussianBlur stdDeviation="9"/></filter>
  <radialGradient id="nFade" cx="50%" cy="50%" r="50%">
    <stop offset="0%"   stop-color="#fff" stop-opacity=".95"/>
    <stop offset="58%"  stop-color="#fff" stop-opacity=".45"/>
    <stop offset="100%" stop-color="#fff" stop-opacity="0"/>
  </radialGradient>
  <mask id="nMask"><rect width="820" height="470" fill="url(#nFade)"/></mask>
</defs>

<rect width="820" height="470" fill="url(#nFundo)"/>
<rect width="820" height="470" fill="url(#nBloom)"/>

<!-- guilhoche engine-turned, contido por mascara radial -->
<g mask="url(#nMask)" opacity=".26">
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(0.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(4.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(9.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(13.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(18.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(22.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(27.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(31.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(36.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(40.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(45.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(49.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(54.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(58.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(63.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(67.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(72.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(76.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(81.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(85.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(90.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(94.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(99.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(103.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(108.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(112.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(117.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(121.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(126.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(130.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(135.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(139.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(144.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(148.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(153.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(157.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(162.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(166.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(171.0 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
<ellipse cx="410" cy="236" rx="252" ry="86" transform="rotate(175.5 410 236)" fill="none" stroke="#D4AF37" stroke-width=".55" opacity=".42"/>
</g>

<!-- moldura: regua dupla chanfrada -->
<path d="M26,0 L794,0 L820,26 L820,444 L794,470 L26,470 L0,444 L0,26 Z"
      fill="none" stroke="url(#nOuroH)" stroke-width="3"/>
<path d="M40,14 L780,14 L806,40 L806,430 L780,456 L40,456 L14,430 L14,40 Z"
      fill="none" stroke="#8A6A14" stroke-width="1" opacity=".8"/>
<path d="M48,22 L772,22 L798,48 L798,422 L772,448 L48,448 L22,422 L22,48 Z"
      fill="none" stroke="url(#nOuro)" stroke-width="1.6" opacity=".85"/>

<!-- ornamentos nos quatro cantos -->
<g transform="translate(62,42) rotate(0) scale(1.0)"><path d="M0,34 L0,0 L34,0" fill="none" stroke="url(#nOuro)" stroke-width="2.2" opacity=".9"/><path d="M7,24 L7,7 L24,7" fill="none" stroke="url(#nOuro)" stroke-width="1" opacity=".65"/><rect x="-3.6" y="-3.6" width="7.2" height="7.2" transform="rotate(45)" fill="url(#nOuro)"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(20,0) rotate(45)" fill="url(#nOuro)" opacity=".8"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(0,20) rotate(45)" fill="url(#nOuro)" opacity=".8"/></g>
<g transform="translate(758,42) rotate(90) scale(1.0)"><path d="M0,34 L0,0 L34,0" fill="none" stroke="url(#nOuro)" stroke-width="2.2" opacity=".9"/><path d="M7,24 L7,7 L24,7" fill="none" stroke="url(#nOuro)" stroke-width="1" opacity=".65"/><rect x="-3.6" y="-3.6" width="7.2" height="7.2" transform="rotate(45)" fill="url(#nOuro)"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(20,0) rotate(45)" fill="url(#nOuro)" opacity=".8"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(0,20) rotate(45)" fill="url(#nOuro)" opacity=".8"/></g>
<g transform="translate(778,428) rotate(180) scale(1.0)"><path d="M0,34 L0,0 L34,0" fill="none" stroke="url(#nOuro)" stroke-width="2.2" opacity=".9"/><path d="M7,24 L7,7 L24,7" fill="none" stroke="url(#nOuro)" stroke-width="1" opacity=".65"/><rect x="-3.6" y="-3.6" width="7.2" height="7.2" transform="rotate(45)" fill="url(#nOuro)"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(20,0) rotate(45)" fill="url(#nOuro)" opacity=".8"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(0,20) rotate(45)" fill="url(#nOuro)" opacity=".8"/></g>
<g transform="translate(42,428) rotate(270) scale(1.0)"><path d="M0,34 L0,0 L34,0" fill="none" stroke="url(#nOuro)" stroke-width="2.2" opacity=".9"/><path d="M7,24 L7,7 L24,7" fill="none" stroke="url(#nOuro)" stroke-width="1" opacity=".65"/><rect x="-3.6" y="-3.6" width="7.2" height="7.2" transform="rotate(45)" fill="url(#nOuro)"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(20,0) rotate(45)" fill="url(#nOuro)" opacity=".8"/><rect x="-2.4" y="-2.4" width="4.8" height="4.8" transform="translate(0,20) rotate(45)" fill="url(#nOuro)" opacity=".8"/></g>

<!-- brilho de verniz no topo -->
<ellipse cx="410" cy="-40" rx="420" ry="150" fill="#F4D45C" opacity=".07" filter="url(#nSuave)"/>

<rect width="820" height="470" filter="url(#nGrao)" opacity=".40" style="mix-blend-mode:overlay"/>
</svg>
<svg class="med" viewBox="0 0 400 400" xmlns="http://www.w3.org/2000/svg">
<defs>
  <linearGradient id="mOuro" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%" stop-color="#FFF6D0"/><stop offset="30%" stop-color="#F4D45C"/>
    <stop offset="62%" stop-color="#C9A32E"/><stop offset="100%" stop-color="#7A5A10"/>
  </linearGradient>
  <linearGradient id="mOuro2" x1="0" y1="1" x2="0" y2="0">
    <stop offset="0%" stop-color="#FFF6D0"/><stop offset="42%" stop-color="#E0BC46"/>
    <stop offset="100%" stop-color="#8A6A14"/>
  </linearGradient>
</defs>
<!-- coroa de louros -->
<g><g><g transform="translate(215.7,355.2) rotate(152.0)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(247.3,348.4) rotate(139.6)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(276.6,334.9) rotate(127.3)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(302.5,315.5) rotate(114.9)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(323.6,291.1) rotate(102.5)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(338.9,262.6) rotate(90.2)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(347.8,231.6) rotate(77.8)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(349.9,199.3) rotate(65.5)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(345.0,167.4) rotate(53.1)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(333.3,137.3) rotate(40.7)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(315.5,110.3) rotate(28.4)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(292.3,87.8) rotate(16.0)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(230.0,326.3) rotate(136.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(256.9,316.2) rotate(122.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(280.8,300.1) rotate(109.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(300.3,278.9) rotate(96.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(314.4,253.8) rotate(82.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(322.4,226.1) rotate(69.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(323.7,197.4) rotate(56.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(318.4,169.1) rotate(42.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(306.7,142.8) rotate(29.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(289.2,119.9) rotate(16.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<circle cx="228.5" cy="340.0" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="274.6" cy="320.9" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="310.8" cy="286.5" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="332.3" cy="241.5" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="336.2" cy="191.7" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="322.1" cy="143.8" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="291.7" cy="104.2" r="3" fill="#E0BC46" opacity=".8"/>
<path d="M215.7,355.2 A150,150 0 0 0 292.3,87.8" fill="none" stroke="#E0BC46" stroke-width="2" opacity=".55"/></g>
<g transform="translate(400.0,0) scale(-1,1)"><g transform="translate(215.7,355.2) rotate(152.0)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(247.3,348.4) rotate(139.6)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(276.6,334.9) rotate(127.3)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(302.5,315.5) rotate(114.9)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(323.6,291.1) rotate(102.5)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(338.9,262.6) rotate(90.2)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(347.8,231.6) rotate(77.8)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(349.9,199.3) rotate(65.5)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(345.0,167.4) rotate(53.1)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(333.3,137.3) rotate(40.7)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(315.5,110.3) rotate(28.4)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(292.3,87.8) rotate(16.0)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="url(#mOuro)" opacity=".95"/></g>
<g transform="translate(230.0,326.3) rotate(136.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(256.9,316.2) rotate(122.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(280.8,300.1) rotate(109.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(300.3,278.9) rotate(96.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(314.4,253.8) rotate(82.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(322.4,226.1) rotate(69.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(323.7,197.4) rotate(56.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(318.4,169.1) rotate(42.7) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(306.7,142.8) rotate(29.3) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<g transform="translate(289.2,119.9) rotate(16.0) scale(.74)"><path d="M0,0 C8,-6 19,-4.5 27,0 C19,4.5 8,6 0,0 Z" fill="#E0BC46" opacity=".80"/></g>
<circle cx="228.5" cy="340.0" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="274.6" cy="320.9" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="310.8" cy="286.5" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="332.3" cy="241.5" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="336.2" cy="191.7" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="322.1" cy="143.8" r="3" fill="#E0BC46" opacity=".8"/>
<circle cx="291.7" cy="104.2" r="3" fill="#E0BC46" opacity=".8"/>
<path d="M215.7,355.2 A150,150 0 0 0 292.3,87.8" fill="none" stroke="#E0BC46" stroke-width="2" opacity=".55"/></g></g>
<!-- placa da medalha -->
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(0.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(4.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(8.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(12.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(17.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(21.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(25.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(30.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(34.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(38.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(42.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(47.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(51.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(55.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(60.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(64.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(68.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(72.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(77.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(81.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(85.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(90.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(94.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(98.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(102.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(107.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(111.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(115.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(120.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(124.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(128.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(132.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(137.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(141.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(145.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(150.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(154.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(158.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(162.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(167.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(171.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(175.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(180.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(184.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(188.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(192.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(197.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(201.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(205.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(210.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(214.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(218.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(222.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(227.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(231.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(235.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(240.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(244.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(248.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(252.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(257.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(261.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(265.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(270.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(274.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(278.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(282.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(287.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(291.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(295.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(300.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(304.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(308.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(312.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(317.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(321.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(325.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(330.0 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(334.3 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(338.6 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(342.9 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(347.1 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(351.4 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<rect x="198.5" y="93.0" width="3" height="7.0" transform="rotate(355.7 200 200)" fill="url(#mOuro2)" opacity=".85"/>
<circle cx="200" cy="200" r="100" fill="url(#mOuro)"/>
<circle cx="200" cy="200" r="91"  fill="#0B0904"/>
<circle cx="200" cy="200" r="86"  fill="none" stroke="url(#mOuro2)" stroke-width="2.4"/>
<circle cx="200" cy="200" r="70"  fill="none" stroke="#8A6A14" stroke-width="1.2" opacity=".9"/>
<g opacity=".5"><ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(0.0 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(8.2 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(16.4 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(24.5 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(32.7 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(40.9 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(49.1 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(57.3 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(65.5 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(73.6 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(81.8 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(90.0 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(98.2 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(106.4 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(114.5 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(122.7 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(130.9 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(139.1 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(147.3 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(155.5 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(163.6 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/>
<ellipse cx="200" cy="200" rx="64" ry="26" transform="rotate(171.8 200 200)" fill="none" stroke="#D4AF37" stroke-width=".5" opacity=".6"/></g>
<circle cx="200" cy="200" r="52" fill="url(#mOuro)" opacity=".16"/>
<polygon points="200.0,142.0 208.8,178.8 241.0,159.0 221.2,191.2 258.0,200.0 221.2,208.8 241.0,241.0 208.8,221.2 200.0,258.0 191.2,221.2 159.0,241.0 178.8,208.8 142.0,200.0 178.8,191.2 159.0,159.0 191.2,178.8" fill="url(#mOuro)" opacity=".96"/>
<polygon points="200.0,170.0 204.6,188.9 221.2,178.8 211.1,195.4 230.0,200.0 211.1,204.6 221.2,221.2 204.6,211.1 200.0,230.0 195.4,211.1 178.8,221.2 188.9,204.6 170.0,200.0 188.9,195.4 178.8,178.8 195.4,188.9" fill="#0B0904" opacity=".9"/>
<circle cx="200" cy="200" r="11" fill="url(#mOuro2)"/>
</svg>
  <div class="txt">
    <div class="banner"><i>&#9670;</i>Championship Night<i>&#9670;</i></div>
    <h1>Bol&atilde;o<em>UFC</em></h1>
    <div class="rule"></div>
    <div class="sub">UVR &middot; Championship Edition</div>
    <div class="tag">Cintur&atilde;o em jogo</div>
    <div class="badge">Title Fight</div>
  </div>
</div>"""


HERO_FIGHTNIGHT = r"""<style>
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;500;600;700&display=swap');
/* Hero da arena. Ocupa a largura toda da tela (ver .fn-hero-mark no extra_css)
   e termina exatamente na cor da página (#08090B): não existe borda de "imagem".
   A arte usa xMidYMid slice: corta as laterais em vez de esticar, então a tela
   do octógono e os refletores ficam proporcionais do celular ao monitor largo. */
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:#08090B;overflow:hidden}
.wrap{position:relative;width:100%;height:100vh;font-family:'Oswald',sans-serif}
.art{position:absolute;inset:0;width:100%;height:100%;display:block}
/* fusão: o pé do hero vira a cor da página, em px reais (não escala com a arte) */
.fusao{position:absolute;inset:0;pointer-events:none;
  background:linear-gradient(180deg,rgba(8,9,11,0) 0%,rgba(8,9,11,0) 58%,
             rgba(8,9,11,.55) 78%,#08090B 100%)}
.txt{position:absolute;inset:0;display:flex;flex-direction:column;
     align-items:center;justify-content:center;text-align:center;padding:12px 24px 0}
.banner{display:inline-flex;align-items:center;gap:.9em;
  font-weight:600;font-size:11px;letter-spacing:.42em;text-transform:uppercase;
  padding:6px 20px 6px 24px;color:#fff;
  background:linear-gradient(180deg,#E01212,#9D0606);
  box-shadow:0 6px 30px rgba(210,10,10,.45);
  clip-path:polygon(7px 0,100% 0,calc(100% - 7px) 100%,0 100%)}
.banner b{font-weight:400;opacity:.72}
h1{font-family:'Anton',sans-serif;font-size:92px;line-height:.82;margin-top:22px;
   text-transform:uppercase;color:#fff;letter-spacing:.004em;
   text-shadow:0 2px 0 #0A0C0F,0 14px 40px rgba(0,0,0,.9)}
h1 em{font-style:normal;display:block;margin-top:-2px;color:transparent;
   -webkit-text-stroke:3.5px #E81515;
   text-shadow:0 0 30px rgba(232,21,21,.55),0 0 2px rgba(232,21,21,.6)}
.rule{position:relative;width:250px;height:2px;margin:22px 0 14px;
  background:linear-gradient(90deg,transparent,#8C939E 18%,#E01212 50%,#8C939E 82%,transparent)}
.rule::after{content:"";position:absolute;top:-3.5px;left:50%;width:9px;height:9px;
  transform:translateX(-50%) rotate(45deg);background:#E01212;box-shadow:0 0 14px rgba(224,18,18,.8)}
.sub{font-size:12.5px;letter-spacing:.46em;color:#EAEEF3;text-transform:uppercase;
     font-weight:600;text-shadow:0 2px 12px rgba(0,0,0,.95);padding-left:.46em}
.tag{margin-top:9px;font-size:11px;letter-spacing:.3em;color:#8C939E;
     font-style:italic;text-transform:uppercase;padding-left:.3em}
/* "It's time" é chamada, não botão: texto entre dois traços vermelhos */
.badge{margin-top:20px;display:inline-flex;align-items:center;gap:14px;
  font-family:'Anton',sans-serif;font-size:13px;letter-spacing:.34em;color:#fff;
  text-transform:uppercase;text-shadow:0 0 18px rgba(232,21,21,.6);padding-left:.34em}
.badge i{display:block;width:26px;height:2px;background:#E01212;box-shadow:0 0 10px rgba(224,18,18,.8)}
.oct-m{display:none}
@media(max-width:640px){
  .oct-d{display:none} .oct-m{display:inline}
  .txt{padding:8px 18px 0}
  .banner{font-size:9px;letter-spacing:.3em;padding:5px 13px 5px 16px}
  h1{font-size:60px;margin-top:18px}
  h1 em{-webkit-text-stroke:2.4px #E81515}
  .rule{width:190px;margin:18px 0 12px}
  .sub{font-size:11px;letter-spacing:.34em;padding-left:.34em}
  .tag{font-size:9.5px;letter-spacing:.22em;padding-left:.22em}
  .badge{margin-top:16px;font-size:11.5px;gap:11px}
  .badge i{width:20px}
}
</style>
<div class="wrap">
<svg class="art" viewBox="0 0 1600 470" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
<defs>
  <!-- base quase na cor da página: só um respiro de aço perto do teto -->
  <linearGradient id="fBase" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#11141A"/>
    <stop offset="45%"  stop-color="#0B0D11"/>
    <stop offset="100%" stop-color="#08090B"/>
  </linearGradient>
  <linearGradient id="fLuz" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#EAF2FF" stop-opacity=".34"/>
    <stop offset="50%"  stop-color="#C8D8F0" stop-opacity=".08"/>
    <stop offset="100%" stop-color="#9FB4D4" stop-opacity="0"/>
  </linearGradient>
  <radialGradient id="fLamp" cx="50%" cy="50%" r="50%">
    <stop offset="0%"   stop-color="#FFFFFF" stop-opacity=".75"/>
    <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
  </radialGradient>
  <!-- tela do octógono -->
  <pattern id="fTela" width="24" height="24" patternUnits="userSpaceOnUse">
    <path d="M0,0 L24,24 M24,0 L0,24" stroke="#9AA2AE" stroke-width="1.2" opacity=".22"/>
    <path d="M0,0 L24,24 M24,0 L0,24" stroke="#EAEEF3" stroke-width=".45" opacity=".16"/>
  </pattern>
  <!-- a tela só aparece onde a luz bate e some antes das bordas -->
  <radialGradient id="fTelaFade" cx="50%" cy="38%" r="46%" gradientTransform="translate(.5 .38) scale(1 1.25) translate(-.5 -.38)">
    <stop offset="0%"   stop-color="#fff" stop-opacity=".9"/>
    <stop offset="50%"  stop-color="#fff" stop-opacity=".35"/>
    <stop offset="100%" stop-color="#fff" stop-opacity="0"/>
  </radialGradient>
  <mask id="fTelaMask"><rect width="1600" height="470" fill="url(#fTelaFade)"/></mask>
  <radialGradient id="fRubro" cx="50%" cy="100%" r="50%">
    <stop offset="0%"   stop-color="#FF2B2B" stop-opacity=".30"/>
    <stop offset="45%"  stop-color="#D20A0A" stop-opacity=".10"/>
    <stop offset="100%" stop-color="#D20A0A" stop-opacity="0"/>
  </radialGradient>
  <radialGradient id="fHalo" cx="50%" cy="50%" r="50%">
    <stop offset="0%"   stop-color="#000" stop-opacity=".55"/>
    <stop offset="100%" stop-color="#000" stop-opacity="0"/>
  </radialGradient>
  <filter id="fBlur" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="16"/></filter>
  <filter id="fGrao" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="19" result="n"/>
    <feColorMatrix in="n" type="saturate" values="0"/>
    <feComponentTransfer><feFuncA type="linear" slope=".22"/></feComponentTransfer>
  </filter>
</defs>

<rect width="1600" height="470" fill="url(#fBase)"/>

<!-- refletores do teto: centrais mais fortes, laterais somem na penumbra -->
<g filter="url(#fBlur)">
  <path d="M776,-20 L824,-20 L1010,470 L590,470 Z" fill="url(#fLuz)"/>
  <path d="M536,-20 L572,-20 L700,470 L380,470 Z" fill="url(#fLuz)" opacity=".7"/>
  <path d="M1028,-20 L1064,-20 L1220,470 L900,470 Z" fill="url(#fLuz)" opacity=".7"/>
  <path d="M300,-20 L330,-20 L420,470 L160,470 Z" fill="url(#fLuz)" opacity=".35"/>
  <path d="M1270,-20 L1300,-20 L1440,470 L1180,470 Z" fill="url(#fLuz)" opacity=".35"/>
</g>
<ellipse cx="800"  cy="0" rx="70" ry="16" fill="url(#fLamp)"/>
<ellipse cx="554"  cy="0" rx="46" ry="11" fill="url(#fLamp)" opacity=".7"/>
<ellipse cx="1046" cy="0" rx="46" ry="11" fill="url(#fLamp)" opacity=".7"/>

<!-- tela do octógono -->
<g mask="url(#fTelaMask)"><rect width="1600" height="470" fill="url(#fTela)"/></g>

<!-- penumbra atrás do letreiro, sem borda: dá leitura sem virar "caixa" -->
<ellipse cx="800" cy="232" rx="260" ry="190" fill="url(#fHalo)"/>

<!-- octógono: só contorno (vermelho por fora, aço por dentro). No celular a
     arte aparece em escala 1:1, então ele tem uma versão menor (.oct-m). -->
<g class="oct-d">
<polygon points="800,52 932,107 987,239 932,371 800,426 668,371 613,239 668,107"
         fill="none" stroke="#D20A0A" stroke-width="2" opacity=".55"/>
<polygon points="800,66 922,117 973,239 922,361 800,412 678,361 627,239 678,117"
         fill="none" stroke="#5A626E" stroke-width="1" opacity=".55"/>
</g>
<g class="oct-m">
<polygon points="800,70 905,113 948,218 905,323 800,366 695,323 652,218 695,113"
         fill="none" stroke="#D20A0A" stroke-width="1.6" opacity=".5"/>
<polygon points="800,82 897,122 937,218 897,314 800,354 703,314 663,218 703,122"
         fill="none" stroke="#5A626E" stroke-width=".9" opacity=".5"/>
</g>

<!-- lona em perspectiva + brilho vermelho subindo do chão -->
<ellipse cx="800" cy="446" rx="190" ry="26" fill="none" stroke="#D20A0A" stroke-width="2" opacity=".45"/>
<rect width="1600" height="470" fill="url(#fRubro)"/>

<rect width="1600" height="470" filter="url(#fGrao)" opacity=".3" style="mix-blend-mode:overlay"/>
</svg>
  <div class="fusao"></div>
  <div class="txt">
    <div class="banner">Ultimate Fighting <b>Championship</b></div>
    <h1>Fight<em>Night</em></h1>
    <div class="rule"></div>
    <div class="sub">Bol&atilde;o UVR</div>
    <div class="tag">Quem cravar mais leva a gl&oacute;ria</div>
    <div class="badge"><i></i>It&rsquo;s Time!<i></i></div>
  </div>
</div>"""

# ── Cinturão em vetor (eventos numerados) ───────────────────────────────────
# Desenho do cinturão UVR (modelo do cinturão "legacy": placa octogonal com aro
# cromado, faixa dourada central, placas laterais, rebites e pontas metálicas).
# Vetor puro: nítido em qualquer tela. Coordenadas em 1000x340, centro (500,170).
# Vermelho só na costura e nos filetes ao lado de "BOLÃO".
def _oct(cx, cy, w, h, c):
    """Pontos de um octógono com chanfro c (largura w, altura h)."""
    x0, x1, y0, y1 = cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2
    pts = [(x0 + c, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1 - c),
           (x1 - c, y1), (x0 + c, y1), (x0, y1 - c), (x0, y0 + c)]
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)

def _rebite(x, y, r=4.2):
    return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="url(#kCromo)" stroke="#2A2E35" stroke-width=".8"/>'
            f'<circle cx="{x - r * .3:.1f}" cy="{y - r * .3:.1f}" r="{r * .35:.1f}" fill="#fff" opacity=".8"/>')

def _tacha(x, y):
    """Tacha dourada abaulada do couro."""
    return (f'<circle cx="{x}" cy="{y + 1.2}" r="6" fill="#000" opacity=".55"/>'
            f'<circle cx="{x}" cy="{y}" r="5.6" fill="url(#kTacha)"/>'
            f'<circle cx="{x - 1.8}" cy="{y - 1.9}" r="1.6" fill="#FFF8DA" opacity=".9"/>')

def _placa_lateral(cx):
    cy = 170
    rebites = "".join(_rebite(cx + dx, cy + dy, 2.6) for dx, dy in ((-29, -29), (29, -29), (29, 29), (-29, 29)))
    return (
        f'<g filter="url(#kSombraP)">'
        f'<polygon points="{_oct(cx, cy, 104, 104, 30)}" fill="#050505"/>'
        f'<polygon points="{_oct(cx, cy, 96, 96, 28)}" fill="url(#kCromo)"/>'
        f'</g>'
        f'<polygon points="{_oct(cx, cy, 88, 88, 25.5)}" fill="url(#kOuro)"/>'
        f'<polygon points="{_oct(cx, cy, 88, 88, 25.5)}" fill="url(#kChanfro)"/>'
        f'<polygon points="{_oct(cx, cy, 72, 72, 21)}" fill="url(#kCampo)" stroke="#5E450F" stroke-width="1.2"/>'
        f'<polygon points="{_oct(cx, cy, 64, 64, 18.5)}" fill="none" stroke="#B8902E" stroke-width=".8" opacity=".7"/>'
        f'<text x="{cx}" y="{cy + 8}" text-anchor="middle" class="kUvrP">UVR</text>'
        f'<line x1="{cx - 16}" y1="{cy + 15}" x2="{cx + 16}" y2="{cy + 15}" stroke="#B8902E" stroke-width="1" opacity=".8"/>'
        + rebites
    )

def _chevron(cx, lado):
    """Seta dourada entre a placa central e a lateral (aponta pra fora)."""
    s = lado
    return (f'<path d="M{cx - 9 * s},{150} L{cx + 7 * s},{170} L{cx - 9 * s},{190} L{cx - 3 * s},{170} Z" '
            f'fill="url(#kOuro)" stroke="#5E450F" stroke-width=".8"/>')

def _ponta(lado):
    """Ponta metálica do cinturão (lado=1 direita, -1 esquerda)."""
    if lado == 1:
        d = "M928,127 L972,127 Q996,127 996,151 L996,189 Q996,213 972,213 L928,213 L944,170 Z"
    else:
        d = "M72,127 L28,127 Q4,127 4,151 L4,189 Q4,213 28,213 L72,213 L56,170 Z"
    x = 966 if lado == 1 else 34
    return (f'<path d="{d}" fill="url(#kOuro)" stroke="#5E450F" stroke-width="1"/>'
            f'<path d="{d}" fill="url(#kChanfro)"/>'
            f'<text x="{x}" y="175" text-anchor="middle" class="kPonta" '
            f'transform="rotate({90 * lado} {x} 170)">UVR</text>')

_TACHAS = "".join(_tacha(x0 + i * 19, y) for x0 in (118, 748) for i in range(8) for y in (156, 184))

CINTO_SVG = (
    '<svg class="cinto" viewBox="0 0 1000 340" xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-label="Cinturão do Bolão UVR">'
    '<defs>'
    # ouro: brilho de metal polido (faixas claras e escuras alternadas)
    '<linearGradient id="kOuro" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0" stop-color="#FFF4C2"/><stop offset=".18" stop-color="#E9C766"/>'
    '<stop offset=".42" stop-color="#A9822A"/><stop offset=".58" stop-color="#D9B44E"/>'
    '<stop offset=".8" stop-color="#7A5A14"/><stop offset="1" stop-color="#C9A13A"/></linearGradient>'
    '<linearGradient id="kOuroH" x1="0" y1="0" x2="1" y2="0">'
    '<stop offset="0" stop-color="#8C6A1C"/><stop offset=".2" stop-color="#F6DE8A"/>'
    '<stop offset=".45" stop-color="#C9A13A"/><stop offset=".6" stop-color="#FFF0B8"/>'
    '<stop offset=".82" stop-color="#B8902E"/><stop offset="1" stop-color="#7A5A14"/></linearGradient>'
    '<linearGradient id="kCromo" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#FFFFFF"/><stop offset=".25" stop-color="#C7CDD6"/>'
    '<stop offset=".5" stop-color="#7C8591"/><stop offset=".7" stop-color="#E9EDF2"/>'
    '<stop offset="1" stop-color="#8B939E"/></linearGradient>'
    '<linearGradient id="kChanfro" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0" stop-color="#fff" stop-opacity=".35"/><stop offset=".45" stop-color="#fff" stop-opacity="0"/>'
    '<stop offset=".55" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".35"/></linearGradient>'
    '<linearGradient id="kBronze" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0" stop-color="#2A1E06"/><stop offset=".55" stop-color="#4A3509"/>'
    '<stop offset="1" stop-color="#6E5212"/></linearGradient>'
    '<radialGradient id="kCampo" cx=".5" cy=".4" r=".7">'
    '<stop offset="0" stop-color="#1D1A15"/><stop offset="1" stop-color="#060505"/></radialGradient>'
    '<radialGradient id="kTacha" cx=".38" cy=".35" r=".7">'
    '<stop offset="0" stop-color="#FFF0B8"/><stop offset=".45" stop-color="#D4AF37"/>'
    '<stop offset="1" stop-color="#6E5212"/></radialGradient>'
    # couro: preto com volume no meio da tira
    '<linearGradient id="kCouro" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0" stop-color="#26231F"/><stop offset=".12" stop-color="#121110"/>'
    '<stop offset=".5" stop-color="#1A1816"/><stop offset=".88" stop-color="#0A0908"/>'
    '<stop offset="1" stop-color="#211E1A"/></linearGradient>'
    '<linearGradient id="kBase" x1="0" y1="0" x2="0" y2="1">'
    '<stop offset="0" stop-color="#2A2622"/><stop offset=".5" stop-color="#0E0D0C"/>'
    '<stop offset="1" stop-color="#1C1916"/></linearGradient>'
    # gravação do couro perto da placa (losangos finos)
    '<pattern id="kGrav" width="10" height="10" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
    '<path d="M0,0 L0,10" stroke="#3A352E" stroke-width="1" opacity=".55"/></pattern>'
    '<filter id="kSombra" x="-5%" y="-20%" width="110%" height="160%">'
    '<feDropShadow dx="0" dy="14" stdDeviation="12" flood-color="#000" flood-opacity=".8"/></filter>'
    '<filter id="kSombraP" x="-20%" y="-20%" width="140%" height="150%">'
    '<feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#000" flood-opacity=".7"/></filter>'
    '<clipPath id="kClipCampo"><polygon points="' + _oct(500, 170, 214, 176, 46) + '"/></clipPath>'
    '</defs>'

    '<g filter="url(#kSombra)">'
    # tira de couro
    '<rect x="20" y="127" width="960" height="86" rx="22" fill="url(#kCouro)"/>'
    '<line x1="40" y1="133.5" x2="960" y2="133.5" stroke="#B3121B" stroke-width="1.3" stroke-dasharray="6 5" opacity=".75"/>'
    '<line x1="40" y1="206.5" x2="960" y2="206.5" stroke="#B3121B" stroke-width="1.3" stroke-dasharray="6 5" opacity=".75"/>'
    # base preta elevada atrás das placas
    '<path d="M290,127 L360,92 L640,92 L710,127 L710,213 L640,248 L360,248 L290,213 Z" fill="url(#kBase)"/>'
    '<path d="M290,127 L360,92 L640,92 L710,127 L710,213 L640,248 L360,248 L290,213 Z" fill="url(#kGrav)"/>'
    '<path d="M290,127 L360,92 L640,92 L710,127" fill="none" stroke="#4A443B" stroke-width="1.2"/>'
    '</g>'
    + _TACHAS + _ponta(-1) + _ponta(1)
    + _chevron(338, -1) + _chevron(662, 1)
    + _placa_lateral(295) + _placa_lateral(705) +

    # placa central: aro cromado, vão preto, moldura de ouro, campo
    '<g filter="url(#kSombraP)">'
    '<polygon points="' + _oct(500, 170, 282, 240, 66) + '" fill="#050505"/>'
    '<polygon points="' + _oct(500, 170, 270, 228, 62) + '" fill="url(#kCromo)"/>'
    '</g>'
    '<polygon points="' + _oct(500, 170, 256, 214, 58) + '" fill="#0A0908"/>'
    '<polygon points="' + _oct(500, 170, 246, 204, 55) + '" fill="url(#kOuro)"/>'
    '<polygon points="' + _oct(500, 170, 246, 204, 55) + '" fill="url(#kChanfro)"/>'
    '<polygon points="' + _oct(500, 170, 226, 186, 50) + '" fill="none" stroke="#5E450F" stroke-width="1.4"/>'
    '<polygon points="' + _oct(500, 170, 214, 176, 46) + '" fill="url(#kCampo)"/>'
    # frisos dourados horizontais do campo
    '<g clip-path="url(#kClipCampo)" stroke="#B8902E" stroke-width="1.6" opacity=".55">'
    + "".join(f'<line x1="380" y1="{y}" x2="620" y2="{y}"/>' for y in (100, 108, 232, 240)) +
    '</g>'
    # barra cromada no topo e na base da placa
    '<rect x="452" y="54" width="96" height="9" rx="2" fill="url(#kCromo)" stroke="#3A3F47" stroke-width=".8"/>'
    '<rect x="452" y="277" width="96" height="9" rx="2" fill="url(#kCromo)" stroke="#3A3F47" stroke-width=".8"/>'
    # "BOLÃO" com filetes vermelhos, "CAMPEÃO" embaixo
    '<line x1="436" y1="122" x2="458" y2="122" stroke="#B3121B" stroke-width="2"/>'
    '<line x1="542" y1="122" x2="564" y2="122" stroke="#B3121B" stroke-width="2"/>'
    '<text x="500" y="126.5" text-anchor="middle" class="kMini">BOL&#195;O</text>'
    '<text x="500" y="226" text-anchor="middle" class="kMini">CAMPE&#195;O</text>'
    # faixa central dourada (sai um pouco das laterais do campo) com UVR em relevo
    '<g filter="url(#kSombraP)">'
    '<path d="M378,170 L396,138 L604,138 L622,170 L604,202 L396,202 Z" fill="url(#kOuroH)"/>'
    '</g>'
    '<path d="M378,170 L396,138 L604,138 L622,170 L604,202 L396,202 Z" fill="url(#kChanfro)"/>'
    '<path d="M390,170 L404,145 L596,145 L610,170 L596,195 L404,195 Z" fill="none" stroke="#5E450F" stroke-width="1.1" opacity=".8"/>'
    # UVR gravado: bronze escuro com fio de luz por baixo (contraste sobre o ouro)
    '<text x="500" y="191.6" text-anchor="middle" class="kUvr kLuz">UVR</text>'
    '<text x="500" y="190" text-anchor="middle" class="kUvr">UVR</text>'
    # rebites nos cantos da moldura de ouro
    + "".join(_rebite(x, y) for x, y in ((450, 82), (550, 82), (612, 135), (612, 205), (550, 258), (450, 258), (388, 205), (388, 135))) +
    '</svg>'
)

# Hero: o cinturão (CINTO_SVG) no centro; fundo, luz e brilho em SVG terminam
# na cor exata da página (#080706). No celular o cinturão é mais largo que a
# tela e as pontas saem pelas bordas.
HERO_CINTURAO = r"""<style>
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;500;600;700&display=swap');
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:#080706;overflow:hidden}
.wrap{position:relative;width:100%;height:100vh;font-family:'Oswald',sans-serif}
.art{position:absolute;inset:0;width:100%;height:100%;display:block}
.fusao{position:absolute;inset:0;pointer-events:none;
  background:linear-gradient(180deg,rgba(8,7,6,0) 0%,rgba(8,7,6,0) 80%,#080706 100%)}
.topo{position:absolute;top:22px;left:0;right:0;display:flex;align-items:center;
  justify-content:center;gap:14px;font-size:10.5px;font-weight:600;letter-spacing:.44em;
  text-transform:uppercase;color:#D9BC6A;padding-left:.44em}
.topo i{display:block;width:34px;height:1px;background:linear-gradient(90deg,transparent,#B8902E)}
.topo i:last-child{transform:scaleX(-1)}
/* cinturão: centrado em y=186; mais largo que a tela no celular */
.cinto{position:absolute;top:186px;left:50%;width:760px;height:auto;aspect-ratio:1000/340;
  transform:translate(-50%,-50%);pointer-events:none;user-select:none;overflow:visible}
@media(min-width:760px){.cinto{width:860px}}
.kUvr{font-family:'Anton',sans-serif;font-size:56px;letter-spacing:4px;fill:url(#kBronze)}
.kUvr.kLuz{fill:#FFF4C2;opacity:.75}
.kUvrP{font-family:'Anton',sans-serif;font-size:22px;letter-spacing:1px;
  fill:url(#kOuro);stroke:#3A2A08;stroke-width:.7;paint-order:stroke}
.kMini{font-family:'Oswald',sans-serif;font-weight:700;font-size:10.5px;letter-spacing:3.2px;fill:#E8C766}
.kPonta{font-family:'Anton',sans-serif;font-size:13px;letter-spacing:1.5px;fill:#3A2A08}
.titulo{position:absolute;top:338px;left:0;right:0;text-align:center;
  font-family:'Anton',sans-serif;font-size:40px;line-height:1;letter-spacing:.06em;
  text-transform:uppercase;padding-left:.06em;
  background:linear-gradient(180deg,#FFF6D0 0%,#F2D27A 38%,#C9A13A 64%,#8C6A1C 100%);
  -webkit-background-clip:text;background-clip:text;color:transparent;
  filter:drop-shadow(0 2px 0 #120E05) drop-shadow(0 10px 24px rgba(0,0,0,.9))}
.filete{position:absolute;top:392px;left:50%;width:220px;height:1px;margin-left:-110px;
  background:linear-gradient(90deg,transparent,#8C6A1C 15%,#B3121B 50%,#8C6A1C 85%,transparent)}
.filete::after{content:"";position:absolute;top:-3.5px;left:50%;width:8px;height:8px;margin-left:-4px;
  transform:rotate(45deg);background:#B3121B;box-shadow:0 0 10px rgba(179,18,27,.8),inset 0 0 0 1px #E8C766}
.tag{position:absolute;top:408px;left:0;right:0;text-align:center;font-size:11px;
  letter-spacing:.32em;color:#A99566;font-style:italic;text-transform:uppercase;padding-left:.32em}
@media(max-width:400px){
  .topo{font-size:9px;letter-spacing:.32em;gap:10px} .topo i{width:20px}
  .cinto{width:720px}
  .titulo{font-size:34px}
  .tag{font-size:9.5px;letter-spacing:.22em}
}
</style>
<div class="wrap">
<svg class="art" viewBox="0 0 2400 440" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
<defs>
  <!-- círculo em px (userSpaceOnUse): em % da arte larga virava faixa achatada -->
  <radialGradient id="cBloom" gradientUnits="userSpaceOnUse" cx="1200" cy="186" r="380">
    <stop offset="0%"   stop-color="#D4AF37" stop-opacity=".26"/>
    <stop offset="55%"  stop-color="#8C6A1C" stop-opacity=".08"/>
    <stop offset="100%" stop-color="#080706" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="cLuz" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0%"   stop-color="#FFF3D6" stop-opacity=".16"/>
    <stop offset="100%" stop-color="#FFF3D6" stop-opacity="0"/>
  </linearGradient>
  <radialGradient id="cChao" cx="50%" cy="50%" r="50%">
    <stop offset="0%"   stop-color="#000" stop-opacity=".7"/>
    <stop offset="100%" stop-color="#000" stop-opacity="0"/>
  </radialGradient>
  <filter id="cDesfoca" x="-30%" y="-10%" width="160%" height="120%"><feGaussianBlur stdDeviation="28"/></filter>
</defs>
<rect width="2400" height="440" fill="#080706"/>
<path d="M1140,-10 L1260,-10 L1440,440 L960,440 Z" fill="url(#cLuz)" filter="url(#cDesfoca)"/>
<rect width="2400" height="440" fill="url(#cBloom)"/>
<!-- sombra do cinturão "pousado" na cena -->
<ellipse cx="1200" cy="318" rx="360" ry="26" fill="url(#cChao)"/>
</svg>
""" + CINTO_SVG + r"""
  <div class="fusao"></div>
  <div class="topo"><i></i>Ultimate Fighting Championship<i></i></div>
  <div class="titulo">Cada luta conta</div>
  <div class="filete"></div>
  <div class="tag">Quem cravar mais leva a noite</div>
</div>"""


# ──────────────────────────────────────────────
# HERO ESPECIAL (tema "especial") — montado a partir do banco
# Uma cor base só (azul-noite/elétrico) em toda a interface; o único dourado da
# página é o cinturão BMF, que fica em destaque no topo. Depois: luta principal
# (ordem 1) em face-off, co-main (ordem 2) numa placa de vidro, o resto do card
# num letreiro e a contagem até os palpites fecharem. Altura fixa em px: o iframe
# do components.html não cresce sozinho, então a soma das seções tem que fechar.
# ──────────────────────────────────────────────
APELIDOS = {"CHARLES OLIVEIRA": "Do Bronx", "ALEX PEREIRA": "Poatan"}

def _perimetro_oct(cx, cy, w, h, c, n):
    """n pontos igualmente espaçados no contorno de um octógono (pra cravar as pedras)."""
    x0, x1, y0, y1 = cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2
    v = [(x0 + c, y0), (x1 - c, y0), (x1, y0 + c), (x1, y1 - c),
         (x1 - c, y1), (x0 + c, y1), (x0, y1 - c), (x0, y0 + c)]
    lados = [(v[i], v[(i + 1) % 8]) for i in range(8)]
    tam = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** .5 for a, b in lados]
    total, pts = sum(tam), []
    for k in range(n):
        d = total * (k + .5) / n
        for (a, b), t in zip(lados, tam):
            if d <= t:
                f = d / t
                pts.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                break
            d -= t
    return pts

def _cinto_bmf_svg():
    """Cinturão BMF estilizado: couro preto com costura e tachas douradas, placas
    laterais, e placa central de campo preto com BMF em ouro e anel de pedras."""
    def gema(x, y, i):
        pisca = (f'<path d="M{x:.1f},{y - 7:.1f} L{x + 1.4:.1f},{y - 1.4:.1f} L{x + 7:.1f},{y:.1f} '
                 f'L{x + 1.4:.1f},{y + 1.4:.1f} L{x:.1f},{y + 7:.1f} L{x - 1.4:.1f},{y + 1.4:.1f} '
                 f'L{x - 7:.1f},{y:.1f} L{x - 1.4:.1f},{y - 1.4:.1f} Z" fill="#fff" opacity="0">'
                 f'<animate attributeName="opacity" values="0;0;1;0;0" keyTimes="0;.42;.5;.58;1" '
                 f'dur="3.2s" begin="{i * .2:.2f}s" repeatCount="indefinite"/></path>') if i % 2 == 0 else ""
        return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.6" fill="#3A2C08"/>'
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.7" fill="url(#bGema)"/>'
                f'<circle cx="{x - 1.2:.1f}" cy="{y - 1.3:.1f}" r="1.1" fill="#fff"/>' + pisca)

    def tacha(x, y):
        return (f'<circle cx="{x}" cy="{y + 1.4}" r="6.2" fill="#000" opacity=".6"/>'
                f'<circle cx="{x}" cy="{y}" r="5.8" fill="url(#bTacha)"/>'
                f'<circle cx="{x - 1.9}" cy="{y - 2}" r="1.7" fill="#FFF8DA" opacity=".9"/>')

    def placa_lat(cx, txt):
        return (f'<g filter="url(#bSombraP)"><rect x="{cx - 56}" y="114" width="112" height="112" rx="20" fill="#050505"/>'
                f'<rect x="{cx - 52}" y="118" width="104" height="104" rx="18" fill="url(#bOuro)"/></g>'
                f'<rect x="{cx - 52}" y="118" width="104" height="104" rx="18" fill="url(#bChanfro)"/>'
                f'<rect x="{cx - 40}" y="130" width="80" height="80" rx="11" fill="url(#bCampo)" stroke="#5E450F" stroke-width="1.4"/>'
                f'<rect x="{cx - 35}" y="135" width="70" height="70" rx="9" fill="none" stroke="#B8902E" stroke-width=".8" opacity=".6"/>'
                f'<text x="{cx}" y="{181}" text-anchor="middle" class="bLat">{txt}</text>')

    def ponta(lado):
        d = ("M934,122 L974,122 Q998,122 998,146 L998,194 Q998,218 974,218 L934,218 L950,170 Z" if lado == 1
             else "M66,122 L26,122 Q2,122 2,146 L2,194 Q2,218 26,218 L66,218 L50,170 Z")
        return f'<path d="{d}" fill="url(#bOuro)" stroke="#5E450F" stroke-width="1"/><path d="{d}" fill="url(#bChanfro)"/>'

    tachas = "".join(tacha(x0 + i * 20, y) for x0 in (92, 788) for i in range(6) for y in (152, 188))
    gemas = "".join(gema(x, y, i) for i, (x, y) in enumerate(_perimetro_oct(500, 170, 290, 226, 60, 24)))
    o = _oct
    return (
        '<svg class="cinto" viewBox="0 0 1000 340" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Cinturão BMF">'
        '<defs>'
        '<linearGradient id="bOuro" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#FFF4C2"/><stop offset=".18" stop-color="#EBC867"/>'
        '<stop offset=".42" stop-color="#A9822A"/><stop offset=".6" stop-color="#DDB851"/>'
        '<stop offset=".82" stop-color="#7A5A14"/><stop offset="1" stop-color="#C9A13A"/></linearGradient>'
        '<linearGradient id="bOuroL" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#FFF6CF"/><stop offset=".35" stop-color="#F2D27A"/>'
        '<stop offset=".55" stop-color="#C9A13A"/><stop offset=".78" stop-color="#FBE7A1"/>'
        '<stop offset="1" stop-color="#9C7A1E"/></linearGradient>'
        '<linearGradient id="bCromo" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#FFFFFF"/><stop offset=".25" stop-color="#C7CDD6"/>'
        '<stop offset=".5" stop-color="#7C8591"/><stop offset=".7" stop-color="#E9EDF2"/>'
        '<stop offset="1" stop-color="#8B939E"/></linearGradient>'
        '<linearGradient id="bChanfro" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#fff" stop-opacity=".35"/><stop offset=".45" stop-color="#fff" stop-opacity="0"/>'
        '<stop offset=".55" stop-color="#000" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".35"/></linearGradient>'
        '<radialGradient id="bCampo" cx=".5" cy=".35" r=".75">'
        '<stop offset="0" stop-color="#1C1A17"/><stop offset="1" stop-color="#040404"/></radialGradient>'
        '<radialGradient id="bTacha" cx=".38" cy=".35" r=".7">'
        '<stop offset="0" stop-color="#FFF0B8"/><stop offset=".45" stop-color="#D4AF37"/>'
        '<stop offset="1" stop-color="#6E5212"/></radialGradient>'
        '<radialGradient id="bGema" cx=".35" cy=".3" r=".8">'
        '<stop offset="0" stop-color="#FFFFFF"/><stop offset=".5" stop-color="#E4EEFF"/>'
        '<stop offset="1" stop-color="#9BB4E0"/></radialGradient>'
        '<linearGradient id="bCouro" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#2A2724"/><stop offset=".12" stop-color="#121110"/>'
        '<stop offset=".5" stop-color="#1B1917"/><stop offset=".88" stop-color="#0A0908"/>'
        '<stop offset="1" stop-color="#24211D"/></linearGradient>'
        '<linearGradient id="bBrilho" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".55"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>'
        '<filter id="bTex" x="0" y="0" width="100%" height="100%">'
        '<feTurbulence type="fractalNoise" baseFrequency="1.1" numOctaves="2" seed="4"/>'
        '<feColorMatrix values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .09 0"/>'
        '<feComposite in2="SourceGraphic" operator="in"/></filter>'
        '<filter id="bSombra" x="-5%" y="-20%" width="110%" height="160%">'
        '<feDropShadow dx="0" dy="16" stdDeviation="14" flood-color="#000" flood-opacity=".85"/></filter>'
        '<filter id="bSombraP" x="-20%" y="-20%" width="140%" height="150%">'
        '<feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#000" flood-opacity=".7"/></filter>'
        '<filter id="bRelevo" x="-5%" y="-10%" width="110%" height="130%">'
        '<feDropShadow dx="0" dy="2.5" stdDeviation="1.2" flood-color="#000" flood-opacity=".9"/></filter>'
        '<clipPath id="bClip"><polygon points="' + o(500, 170, 312, 246, 64) + '"/>'
        '<rect x="196" y="118" width="104" height="104" rx="18"/><rect x="700" y="118" width="104" height="104" rx="18"/></clipPath>'
        '</defs>'
        # alça de couro com textura e costura dourada
        '<g filter="url(#bSombra)">'
        '<rect x="14" y="122" width="972" height="96" rx="26" fill="url(#bCouro)"/>'
        '<rect x="14" y="122" width="972" height="96" rx="26" fill="#000" filter="url(#bTex)"/>'
        '</g>'
        '<line x1="34" y1="130" x2="966" y2="130" stroke="#B8902E" stroke-width="1.3" stroke-dasharray="7 5" opacity=".75"/>'
        '<line x1="34" y1="210" x2="966" y2="210" stroke="#B8902E" stroke-width="1.3" stroke-dasharray="7 5" opacity=".75"/>'
        + tachas + ponta(-1) + ponta(1)
        + placa_lat(248, "UFC") + placa_lat(752, "335") +
        # placa central: aro cromado, vão preto, moldura de ouro, anel de pedras, campo preto
        '<g filter="url(#bSombraP)">'
        '<polygon points="' + o(500, 170, 340, 272, 74) + '" fill="#050505"/>'
        '<polygon points="' + o(500, 170, 328, 260, 70) + '" fill="url(#bCromo)"/>'
        '</g>'
        '<polygon points="' + o(500, 170, 316, 250, 66) + '" fill="#0A0908"/>'
        '<polygon points="' + o(500, 170, 310, 244, 64) + '" fill="url(#bOuro)"/>'
        '<polygon points="' + o(500, 170, 310, 244, 64) + '" fill="url(#bChanfro)"/>'
        '<polygon points="' + o(500, 170, 266, 204, 52) + '" fill="url(#bCampo)" stroke="#5E450F" stroke-width="1.6"/>'
        '<polygon points="' + o(500, 170, 254, 192, 49) + '" fill="none" stroke="#B8902E" stroke-width=".9" opacity=".55"/>'
        + gemas +
        # textos: UFC em cima, BMF grande em ouro com relevo, CAMPEÃO embaixo
        '<line x1="446" y1="108" x2="470" y2="108" stroke="#B8902E" stroke-width="1.6"/>'
        '<line x1="530" y1="108" x2="554" y2="108" stroke="#B8902E" stroke-width="1.6"/>'
        '<text x="500" y="113" text-anchor="middle" class="bMini">UFC</text>'
        '<g filter="url(#bRelevo)"><text x="500" y="214" text-anchor="middle" class="bBMF">BMF</text></g>'
        '<text x="500" y="214" text-anchor="middle" class="bBMF bFio">BMF</text>'
        '<line x1="432" y1="236" x2="568" y2="236" stroke="#B8902E" stroke-width="1" opacity=".7"/>'
        '<text x="500" y="254" text-anchor="middle" class="bMini">CAMPE&#195;O</text>'
        # reflexo de luz que passa pelas placas de tempos em tempos
        '<g clip-path="url(#bClip)"><g transform="skewX(-22)">'
        '<rect x="120" y="0" width="70" height="340" fill="url(#bBrilho)">'
        '<animate attributeName="x" values="120;980;980" keyTimes="0;.32;1" dur="5s" repeatCount="indefinite"/>'
        '</rect></g></g>'
        '</svg>'
    )

CINTO_BMF = _cinto_bmf_svg()

_ESP_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;500;600&family=Inter:wght@400;600&family=JetBrains+Mono:wght@500;700&display=swap');
:root{--bg:#04060C;--b:#3D7BFF;--b2:#8FB3FF;--b3:#1B3F9E;--tx:#fff;--mu:#8590A8;
  --vidro:rgba(143,179,255,.045);--fio:rgba(143,179,255,.13)}
*{box-sizing:border-box;margin:0;padding:0}
html,body{background:var(--bg);color:var(--tx);font-family:'Inter',sans-serif;overflow:hidden}
.wrap{position:relative;width:100%;height:__H__px;overflow:hidden;background:var(--bg)}
/* fundo: luz azul de arena, grade técnica e grão */
.bg{position:absolute;inset:0;pointer-events:none;
  background:
    radial-gradient(48% 14% at 50% 0%,rgba(61,123,255,.30),transparent 75%),
    radial-gradient(60% 18% at 50% 40%,rgba(27,63,158,.22),transparent 75%),
    radial-gradient(70% 14% at 50% 70%,rgba(61,123,255,.08),transparent 75%)}
.grade{position:absolute;inset:0;pointer-events:none;opacity:.5;
  background-image:linear-gradient(rgba(143,179,255,.045) 1px,transparent 1px),
    linear-gradient(90deg,rgba(143,179,255,.045) 1px,transparent 1px);
  background-size:44px 44px;
  -webkit-mask-image:linear-gradient(180deg,#000 0,rgba(0,0,0,.55) 35%,transparent 90%);
          mask-image:linear-gradient(180deg,#000 0,rgba(0,0,0,.55) 35%,transparent 90%)}
.grao{position:absolute;inset:0;pointer-events:none;opacity:.10;mix-blend-mode:overlay;
  background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='160' height='160'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2' stitchTiles='stitch'/></filter><rect width='100%' height='100%' filter='url(%23n)'/></svg>")}
.col{position:relative;max-width:620px;margin:0 auto}

/* topo */
.top{height:58px;display:flex;align-items:center;justify-content:space-between;padding:0 18px}
.pill{font:700 12px 'JetBrains Mono',monospace;letter-spacing:.08em;color:#fff;background:var(--b);
  padding:5px 9px;border-radius:3px;white-space:nowrap;flex:none;box-shadow:0 0 18px rgba(61,123,255,.45)}
.meta{font:500 11px 'JetBrains Mono',monospace;letter-spacing:.12em;color:var(--mu);text-transform:uppercase;white-space:nowrap;margin-left:12px}
@media (max-width:480px){.meta .longo{display:none}}
.vivo{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--b2);margin-right:7px;animation:pulso 1.8s infinite}

/* cinturão em destaque: o único dourado da página */
.trofeu{height:360px;position:relative;text-align:center}
.foco{position:absolute;left:50%;top:-58px;width:760px;height:360px;transform:translateX(-50%);pointer-events:none;
  background:linear-gradient(180deg,rgba(143,179,255,.20),rgba(61,123,255,.06) 55%,transparent);
  clip-path:polygon(41% 0,59% 0,92% 100%,8% 100%);filter:blur(6px)}
.halo{position:absolute;left:50%;top:150px;width:520px;height:150px;transform:translate(-50%,-50%);pointer-events:none;
  background:radial-gradient(closest-side,rgba(232,190,90,.30),rgba(232,190,90,.06) 60%,transparent)}
.chao2{position:absolute;left:50%;top:232px;width:440px;height:34px;transform:translateX(-50%);pointer-events:none;
  background:radial-gradient(closest-side,rgba(61,123,255,.45),transparent);filter:blur(4px)}
.kick{position:relative;display:flex;align-items:center;justify-content:center;gap:10px;height:22px;
  font:600 11px 'Oswald',sans-serif;letter-spacing:.42em;color:var(--b2);text-transform:uppercase}
.kick i{display:block;width:26px;height:1px;background:linear-gradient(90deg,transparent,var(--b2))}
.kick i:last-child{background:linear-gradient(90deg,var(--b2),transparent)}
.cintobox{position:relative;height:200px;margin-top:6px;overflow:visible}
.cinto{position:absolute;left:50%;top:0;height:200px;width:auto;transform:translateX(-50%);
  animation:flutua 6s ease-in-out infinite}
.bMini{font:600 15px 'Oswald',sans-serif;letter-spacing:.34em;fill:#E9C766}
.bLat{font:400 30px 'Anton',sans-serif;letter-spacing:.04em;fill:#E9C766}
.bBMF{font:400 104px 'Anton',sans-serif;letter-spacing:.03em;fill:url(#bOuroL)}
.bFio{fill:none;stroke:#FFF4C2;stroke-width:.8;opacity:.55}
.tit{position:relative;font-family:'Anton',sans-serif;font-weight:400;text-transform:uppercase;line-height:1;
  font-size:min(46px,8.4vw);letter-spacing:.015em;margin-top:14px;white-space:nowrap}
.tit em{font-style:normal;color:var(--b2);text-shadow:0 0 28px rgba(61,123,255,.55)}
.tit .la{color:var(--mu);font-size:.62em;letter-spacing:.04em;vertical-align:.12em}
.sub{position:relative;font:400 13.5px/1.5 'Inter',sans-serif;color:#B7BFD0;max-width:450px;margin:10px auto 0;padding:0 18px}
.sub b{color:#fff;font-weight:600}

/* blocos de luta */
.tagrow{display:flex;justify-content:center;gap:8px;height:26px}
.tag{font:600 10.5px 'Oswald',sans-serif;letter-spacing:.2em;text-transform:uppercase;padding:5px 10px;border-radius:2px;white-space:nowrap}
.t-b{background:var(--b);color:#fff}
.t-ln{color:var(--b2);box-shadow:inset 0 0 0 1px rgba(143,179,255,.42)}
.t-ln .es{color:#E9C766}

.main{height:536px;padding-top:6px}
.palco{position:relative;height:262px;margin-top:10px;overflow:hidden}
.fant{position:absolute;font-family:'Anton',sans-serif;font-size:118px;line-height:1;white-space:nowrap;
  color:transparent;-webkit-text-stroke:1.4px rgba(143,179,255,.16);text-transform:uppercase;letter-spacing:.02em}
.fant.a{top:4px;left:-6px}
.fant.b{top:112px;right:-6px}
.risco{position:absolute;inset:0;background:linear-gradient(104deg,transparent 49.7%,rgba(143,179,255,.8) 50%,transparent 50.3%);
  -webkit-mask-image:linear-gradient(180deg,transparent,#000 25%,#000 70%,transparent);
          mask-image:linear-gradient(180deg,transparent,#000 25%,#000 70%,transparent)}
.luz{position:absolute;inset:0;background:
  radial-gradient(40% 55% at 20% 60%,rgba(27,63,158,.55),transparent 70%),
  radial-gradient(40% 55% at 80% 60%,rgba(61,123,255,.35),transparent 70%)}
.lado{position:absolute;bottom:0;width:60%;height:100%;overflow:hidden}
.lado.a{left:-6%;-webkit-mask-image:linear-gradient(90deg,#000 70%,transparent);mask-image:linear-gradient(90deg,#000 70%,transparent);
  animation:entraE .9s cubic-bezier(.2,.8,.2,1) both .2s}
.lado.b{right:-6%;-webkit-mask-image:linear-gradient(270deg,#000 70%,transparent);mask-image:linear-gradient(270deg,#000 70%,transparent);
  animation:entraD .9s cubic-bezier(.2,.8,.2,1) both .2s}
.lado img{position:absolute;bottom:0;left:50%;height:250px;width:auto;transform:translateX(-50%)}
.lado.a img{filter:drop-shadow(-10px 0 26px rgba(61,123,255,.45))}
.lado.b img{filter:drop-shadow(10px 0 26px rgba(143,179,255,.40))}
.ini{position:absolute;bottom:30px;left:50%;transform:translateX(-50%);width:150px;height:150px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;font:400 54px 'Anton',sans-serif;color:#fff;
  background:radial-gradient(circle at 50% 35%,#1A2236,#080B14);box-shadow:inset 0 0 0 2px var(--fio)}
.chao{position:absolute;left:0;right:0;bottom:0;height:70px;background:linear-gradient(180deg,transparent,var(--bg))}
.vs{position:absolute;left:50%;top:132px;transform:translate(-50%,-50%);width:66px;height:66px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;font:400 24px 'Anton',sans-serif;letter-spacing:.04em;color:#fff;
  background:linear-gradient(135deg,var(--b2),var(--b) 50%,var(--b3));
  box-shadow:0 0 0 6px rgba(4,6,12,.85),0 0 40px rgba(61,123,255,.6);animation:bate 2.4s ease-in-out infinite;z-index:3}

.nomes{display:flex;justify-content:space-between;gap:12px;height:86px;padding:0 18px;margin-top:4px}
.nm{width:50%;min-width:0}
.nm.b{text-align:right}
.pn{display:flex;align-items:center;gap:7px;font:500 12px 'Oswald',sans-serif;letter-spacing:.24em;color:var(--mu);text-transform:uppercase;height:18px}
.nm.b .pn{justify-content:flex-end}
.pn img{height:13px;width:auto;border-radius:2px;box-shadow:0 0 0 1px rgba(255,255,255,.15)}
.sn{font-family:'Anton',sans-serif;text-transform:uppercase;line-height:1.02;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  font-size:min(38px,9.6vw);margin-top:2px}
.ap{font:600 12px 'Oswald',sans-serif;letter-spacing:.18em;text-transform:uppercase;color:var(--b2);height:16px;margin-top:2px}

/* tale of the tape */
.fita{margin:8px 16px 0;border-top:1px solid var(--fio)}
.lin{display:grid;grid-template-columns:1fr 96px 1fr;align-items:center;height:46px;border-bottom:1px solid var(--fio)}
.lin .v{font:700 17px 'JetBrains Mono',monospace;color:#fff}
.lin .v.b{text-align:right}
.lin .r{font:600 9.5px 'Oswald',sans-serif;letter-spacing:.26em;color:var(--mu);text-align:center;text-transform:uppercase}
.barra{height:3px;border-radius:2px;margin-top:6px;background:rgba(143,179,255,.08);overflow:hidden}
.barra i{display:block;height:100%;border-radius:2px;background:linear-gradient(90deg,var(--b3),var(--b))}
.v.b .barra{transform:scaleX(-1)}
.v.b .barra i{background:linear-gradient(90deg,var(--b),var(--b2))}
.forma{display:flex;gap:5px}
.v.b .forma{justify-content:flex-end}
.forma span{width:22px;height:22px;border-radius:3px;display:flex;align-items:center;justify-content:center;
  font:700 11px 'JetBrains Mono',monospace}
.fV{background:var(--b);color:#fff}
.fD{background:transparent;color:#5D6780;box-shadow:inset 0 0 0 1px rgba(143,179,255,.18)}
.fN{background:transparent;color:var(--mu);box-shadow:inset 0 0 0 1px rgba(143,179,255,.18)}

/* co-main: placa de vidro */
.co{height:366px;padding:0 14px}
.vidro{height:100%;border-radius:14px;padding:16px 4px 0;background:linear-gradient(180deg,rgba(143,179,255,.07),rgba(143,179,255,.015));
  box-shadow:inset 0 0 0 1px var(--fio),0 30px 60px -30px rgba(0,0,0,.8);position:relative;overflow:hidden}
.vidro::before{content:"";position:absolute;left:0;right:0;top:0;height:2px;background:linear-gradient(90deg,transparent,var(--b),var(--b2),var(--b),transparent)}
.duelo{display:grid;grid-template-columns:1fr 44px 1fr;align-items:start;height:160px;margin-top:12px;padding:0 10px}
.lut{display:flex;flex-direction:column;align-items:center;min-width:0}
.foto{width:94px;height:94px;border-radius:50%;overflow:hidden;position:relative;
  background:radial-gradient(circle at 50% 30%,#18203A,#070A12)}
.foto img{position:absolute;bottom:-4px;left:50%;height:118px;width:auto;transform:translateX(-50%)}
.foto .ini2{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font:400 34px 'Anton',sans-serif}
.lut.a .foto{box-shadow:0 0 0 2px var(--b),0 0 26px rgba(61,123,255,.4)}
.lut.b .foto{box-shadow:0 0 0 2px var(--b2),0 0 26px rgba(143,179,255,.35)}
.lut .sn{font-size:min(26px,6.6vw);margin-top:9px;max-width:100%;text-align:center}
.lut .ap{text-align:center;height:14px;font-size:11px}
.mini-vs{font:400 20px 'Anton',sans-serif;color:var(--mu);text-align:center;padding-top:36px}
.co .fita{margin:8px 6px 0}
.co .lin{height:42px}

/* letreiro */
.letreiro{height:46px;margin-top:22px;display:flex;align-items:center;border-top:1px solid var(--fio);border-bottom:1px solid var(--fio);
  background:rgba(143,179,255,.025);overflow:hidden;position:relative}
.letreiro .rot{flex:none;height:100%;display:flex;align-items:center;padding:0 20px 0 12px;background:var(--b);color:#fff;
  font:600 11px 'Oswald',sans-serif;letter-spacing:.22em;text-transform:uppercase;z-index:2;
  clip-path:polygon(0 0,100% 0,calc(100% - 10px) 100%,0 100%)}
.trilho{display:flex;white-space:nowrap;animation:corre 38s linear infinite}
.trilho span{font:600 13px 'Oswald',sans-serif;letter-spacing:.14em;text-transform:uppercase;color:#C9D2E6;padding:0 16px}
.trilho span b{color:var(--b2);font-weight:600;margin:0 6px}
.trilho span i{color:var(--b);font-style:normal;margin-left:16px}

/* contagem */
.conta{height:96px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px}
.conta .t{font:600 10.5px 'Oswald',sans-serif;letter-spacing:.32em;color:var(--mu);text-transform:uppercase}
.dig{display:flex;gap:8px}
.dig div{min-width:58px;padding:6px 0 5px;border-radius:8px;text-align:center;background:var(--vidro);box-shadow:inset 0 0 0 1px var(--fio)}
.dig b{display:block;font:700 22px 'JetBrains Mono',monospace;color:#fff;line-height:1.1}
.dig small{display:block;font:500 8.5px 'Oswald',sans-serif;letter-spacing:.22em;color:var(--mu)}
.fechado{font:400 26px 'Anton',sans-serif;letter-spacing:.04em;text-transform:uppercase;color:#fff}
.fechado span{color:var(--b2)}

/* entrada */
.sobe{animation:sobe .8s cubic-bezier(.2,.8,.2,1) both}
.d1{animation-delay:.05s}.d2{animation-delay:.15s}.d3{animation-delay:.3s}.d4{animation-delay:.45s}.d5{animation-delay:.6s}
@keyframes sobe{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
@keyframes entraE{from{opacity:0;transform:translateX(-40px)}to{opacity:1;transform:none}}
@keyframes entraD{from{opacity:0;transform:translateX(40px)}to{opacity:1;transform:none}}
@keyframes flutua{0%,100%{transform:translate(-50%,0)}50%{transform:translate(-50%,-4px)}}
@keyframes bate{0%,100%{box-shadow:0 0 0 6px rgba(4,6,12,.85),0 0 30px rgba(61,123,255,.45)}50%{box-shadow:0 0 0 6px rgba(4,6,12,.85),0 0 56px rgba(61,123,255,.8)}}
@keyframes pulso{0%{box-shadow:0 0 0 0 rgba(143,179,255,.6)}70%{box-shadow:0 0 0 8px rgba(143,179,255,0)}100%{box-shadow:0 0 0 0 rgba(143,179,255,0)}}
@keyframes corre{from{transform:translateX(0)}to{transform:translateX(-50%)}}
@media (prefers-reduced-motion:reduce){*{animation:none!important}}
"""

def hero_especial(lutas: "pd.DataFrame", cfg: dict, tema: dict) -> tuple:
    """Devolve (html, altura) do hero especial. Sem lutas, cai no hero do cinturão."""
    import html as _h
    if lutas is None or lutas.empty:
        return HERO_CINTURAO, 440
    lt = lutas.sort_values("ordem", na_position="last").reset_index(drop=True)
    info = tema.get("hero_info", {})
    e = lambda x: _h.escape(str(x or ""))

    def partes(nome):
        p = str(nome or "").split()
        return (" ".join(p[:-1]), p[-1]) if len(p) > 1 else ("", p[0] if p else "")

    def iniciais(nome):
        p = str(nome or "").split()
        return ((p[0][0] + p[-1][0]) if len(p) > 1 else (p[0][:2] if p else "?")).upper()

    def lado(row, k):
        nome = str(row[f"lutador_{k}"]).strip()
        hist = parse_hist(row.get(f"hist_{k}", ""))[:3]
        rec = fmt_cartel(row.get(f"rec_{k}", ""))
        vit = int(rec.split("-")[0]) if rec and rec.split("-")[0].isdigit() else 0
        return {
            "pn": partes(nome)[0], "sn": partes(nome)[1],
            "ap": APELIDOS.get(_norm_nome(nome), ""), "ini": iniciais(nome),
            "foto": str(row.get(f"foto_{k}", "") or ""), "band": str(row.get(f"band_{k}", "") or ""),
            "rec": rec or "—", "vit": vit, "idade": fmt_idade(row.get(f"nasc_{k}", "")).replace(" anos", "") or "—",
            "forma": [h.get("r", "") for h in hist],
        }

    def forma_html(f):
        if not f:
            return '<div class="forma"><span class="fN">—</span></div>'
        cls = {"V": "fV", "D": "fD"}
        return '<div class="forma">' + "".join(
            f'<span class="{cls.get(r, "fN")}">{e(r)}</span>' for r in f) + "</div>"

    def fita(a, b):
        mx = max(a["vit"], b["vit"], 1)
        return f"""<div class="fita">
  <div class="lin"><div class="v a">{e(a['rec'])}<div class="barra"><i style="width:{a['vit']/mx*100:.0f}%"></i></div></div>
    <div class="r">Cartel</div>
    <div class="v b">{e(b['rec'])}<div class="barra"><i style="width:{b['vit']/mx*100:.0f}%"></i></div></div></div>
  <div class="lin"><div class="v a">{e(a['idade'])}</div><div class="r">Idade</div><div class="v b">{e(b['idade'])}</div></div>
  <div class="lin"><div class="v a">{forma_html(a['forma'])}</div><div class="r">Últimas 3</div><div class="v b">{forma_html(b['forma'])}</div></div>
</div>"""

    def pn_html(x, direita=False):
        band = f'<img src="{e(x["band"])}" alt="">' if x["band"] else ""
        return f'<div class="pn">{"" if direita else band}{e(x["pn"])}{band if direita else ""}</div>'

    def ap_html(x):
        return f'“{e(x["ap"])}”' if x["ap"] else ""

    # ── o cinturão em destaque ──
    trofeu = f"""
<section class="trofeu col sobe d2">
  <div class="foco"></div><div class="halo"></div><div class="chao2"></div>
  <div class="kick"><i></i>{e(info.get('kicker', 'Valendo o cinturão'))}<i></i></div>
  <div class="cintobox">{CINTO_BMF}</div>
  <div class="tit">{info.get('titulo_html', '')}</div>
  <p class="sub">{info.get('sub_html', '')}</p>
</section>"""

    # ── luta principal ──
    m = lt.iloc[0]
    a, b = lado(m, 1), lado(m, 2)
    def foto_grande(x):
        return (f'<img src="{e(x["foto"])}" alt="">' if x["foto"]
                else f'<div class="ini">{e(x["ini"])}</div>')
    principal = f"""
<section class="main col sobe d3">
  <div class="tagrow"><span class="tag t-b">Luta principal</span><span class="tag t-ln">{info.get('main_tag_html', 'Main event · 5 rounds')}</span></div>
  <div class="palco">
    <div class="luz"></div>
    <div class="fant a">{e(a['sn'])}</div><div class="fant b">{e(b['sn'])}</div>
    <div class="risco"></div>
    <div class="lado a">{foto_grande(a)}</div>
    <div class="lado b">{foto_grande(b)}</div>
    <div class="chao"></div>
    <div class="vs">VS</div>
  </div>
  <div class="nomes">
    <div class="nm a">{pn_html(a)}<div class="sn">{e(a['sn'])}</div><div class="ap">{ap_html(a)}</div></div>
    <div class="nm b">{pn_html(b, True)}<div class="sn">{e(b['sn'])}</div><div class="ap">{ap_html(b)}</div></div>
  </div>
  {fita(a, b)}
</section>"""

    # ── co-main ──
    comain = ""
    if len(lt) > 1:
        c = lt.iloc[1]
        ca, cb = lado(c, 1), lado(c, 2)
        def foto_peq(x):
            return (f'<img src="{e(x["foto"])}" alt="">' if x["foto"]
                    else f'<div class="ini2">{e(x["ini"])}</div>')
        comain = f"""
<section class="co col sobe d4"><div class="vidro">
  <div class="tagrow"><span class="tag t-b">Co-main</span><span class="tag t-ln">{e(info.get('co_tag', 'Co-main event'))}</span></div>
  <div class="duelo">
    <div class="lut a"><div class="foto">{foto_peq(ca)}</div><div class="sn">{e(ca['sn'])}</div><div class="ap">{ap_html(ca)}</div></div>
    <div class="mini-vs">VS</div>
    <div class="lut b"><div class="foto">{foto_peq(cb)}</div><div class="sn">{e(cb['sn'])}</div><div class="ap">{ap_html(cb)}</div></div>
  </div>
  {fita(ca, cb)}
</div></section>"""

    # ── letreiro com o resto do card ──
    resto = [f'{e(partes(r["lutador_1"])[1])}<b>×</b>{e(partes(r["lutador_2"])[1])}' for _, r in lt.iloc[2:].iterrows()]
    letreiro = ""
    if resto:
        itens = "".join(f"<span>{x}<i>◆</i></span>" for x in resto)
        letreiro = (f'<div class="letreiro sobe d5"><div class="rot">Também no card</div>'
                    f'<div class="trilho">{itens}{itens}</div></div>')

    # ── contagem até os palpites fecharem ──
    alvo = ""
    try:
        alvo = datetime.strptime(str(cfg.get("fechamento") or "").strip(), "%d/%m/%Y %H:%M").strftime("%Y-%m-%dT%H:%M:00-03:00")
    except Exception:
        pass
    if cfg.get("bloqueado"):
        conta = '<div class="fechado">Palpites <span>encerrados</span> · boa luta</div>'
    elif alvo:
        conta = ('<div class="t">Palpites fecham em</div><div class="dig" id="dig">'
                 + "".join(f'<div><b id="{k}">--</b><small>{n}</small></div>'
                           for k, n in (("cd", "DIAS"), ("ch", "HORAS"), ("cm", "MIN"), ("cs", "SEG")))
                 + "</div>")
    else:
        conta = '<div class="fechado">Palpites <span>abertos</span> · crava aí ↓</div>'

    H = 58 + 360 + 536 + (366 if comain else 0) + (68 if letreiro else 0) + 96 + 14
    corpo = f"""
<div class="wrap"><div class="bg"></div><div class="grade"></div><div class="grao"></div>
<header class="top col sobe d1"><span class="pill">{e(info.get('evento', 'UFC'))}</span>
  <span class="meta"><span class="vivo"></span>{e(info.get('data', ''))}<span class="longo">{e(info.get('local', ''))}</span></span></header>
{trofeu}
{principal}
{comain}
{letreiro}
<div class="conta col sobe d5">{conta}</div>
</div>
<script>
(function(){{
  var alvo = "{alvo}"; if(!alvo || !document.getElementById("cd")) return;
  var t = new Date(alvo).getTime();
  function z(n){{return (n<10?"0":"")+n}}
  function tick(){{
    var d = t - Date.now();
    if(d <= 0){{ document.getElementById("dig").outerHTML = '<div class="fechado">Palpites <span>encerrados</span></div>'; return; }}
    document.getElementById("cd").textContent = z(Math.floor(d/864e5));
    document.getElementById("ch").textContent = z(Math.floor(d%864e5/36e5));
    document.getElementById("cm").textContent = z(Math.floor(d%36e5/6e4));
    document.getElementById("cs").textContent = z(Math.floor(d%6e4/1e3));
    setTimeout(tick, 1000);
  }}
  tick();
}})();
</script>"""
    return "<style>" + _ESP_CSS.replace("__H__", str(H)) + "</style>" + corpo, H


THEMES = {
    "fightnight": {
        "label": "UFC Fight Night",
        "accent": "#D20A0A", "accent_bright": "#FF2B2B", "accent_dark": "#7d0505",
        # prata no lugar do dourado: Fight Night nao e evento de cinturao
        "gold": "#C8CDD6", "gold_bright": "#EAEEF3", "gold_dark": "#8C939E",
        "bg": "#08090B", "bg_dark": "#000000", "surface": "#101216", "surface_2": "#171A20",
        "border": "#252A33", "text": "#ffffff", "muted": "#79818F",
        "hero_glow": "rgba(210,10,10,.28)",
        "hero_bg": "linear-gradient(180deg,#101318 0%,#08090B 58%,#000 100%)",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "", "ghost_r_size": "0", "ghost_r_op": "0",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Ultimate Fighting Championship",
        "title_a": "Fight", "title_b": "Night",
        "title_sub": "Bol\u00e3o UVR",
        "subtitle": "Quem cravar mais leva a gl\u00f3ria",
        "badge": "It\u2019s Time!",
        "venue": "", "date": "",
        "hero_art": HERO_FIGHTNIGHT, "hero_art_h": 470,
        # hero de ponta a ponta da tela (ver .fn-hero-mark abaixo)
        "hero_full": True,
        "extra_css": """
/* ═══ UFC FIGHT NIGHT — o hero é SVG (HERO_FIGHTNIGHT); aqui o resto da página ═══ */

/* Página numa cor só (#08090B): o hero termina exatamente nela, então não
   sobra borda de "imagem colada". Sem o brilho vermelho no canto esquerdo. */
html,body,[data-testid="stAppViewContainer"]{background:#08090B!important}
.event-info{
  background:linear-gradient(180deg,#12161B,#0A0C10);
  border:1px solid var(--border);
  border-left:3px solid var(--ufc-red);
  border-radius:0;
}
.event-info .venue{color:#EAEEF3; letter-spacing:.3em}
.event-info .date{color:var(--muted)}

/* abas: sublinhado vermelho de transmissão */
[data-testid="stTabs"] button[role="tab"][aria-selected="true"]{
  color:#fff; border-bottom-color:var(--ufc-red);
}
.section-title{
  color:#EAEEF3; letter-spacing:.14em;
  /* a regra global põe borda vermelha cheia; aqui fica só a barra curta do ::after */
  border-bottom:none!important; padding-bottom:0!important;
}
.section-title::after{
  content:""; display:block; width:48px; height:3px; margin-top:7px;
  background:var(--ufc-red);
}
.admin-section{color:var(--ufc-red-bright)}

/* cards de luta: corte diagonal de lower-third */
.fight-card{
  border-radius:0;
  border-color:#1E242C;
  clip-path:polygon(0 0, 100% 0, 100% calc(100% - 14px), calc(100% - 14px) 100%, 0 100%);
  box-shadow:inset 3px 0 0 rgba(210,10,10,.55);
}
.fight-card:hover{border-color:#39424E; box-shadow:inset 3px 0 0 var(--ufc-red)}
.fight-tag{
  border-radius:0; letter-spacing:.2em;
  background:var(--ufc-red); color:#fff;
  clip-path:polygon(5px 0,100% 0,calc(100% - 5px) 100%,0 100%);
}

/* ranking: cabeçalho de aço escovado */
.rank-table th{
  background:linear-gradient(180deg,#1A1F26,#0E1216);
  color:#C8CDD6; border-bottom-color:var(--ufc-red);
  letter-spacing:.16em;
}
.rank-table tr.top-1 td{
  color:#fff; background:rgba(210,10,10,.10);
  box-shadow:inset 3px 0 0 var(--ufc-red);
}

/* botões: bloco vermelho angular */
div[data-testid="stButton"]>button{
  background:linear-gradient(180deg,#E01212,#9D0606)!important;
  color:#fff!important;
  border:none!important;
  border-radius:0!important;
  font-family:'Anton',sans-serif!important;
  letter-spacing:.2em!important;
  clip-path:polygon(10px 0,100% 0,calc(100% - 10px) 100%,0 100%);
}
div[data-testid="stButton"]>button:hover{
  background:linear-gradient(180deg,#FF2B2B,#C00909)!important;
  box-shadow:0 4px 24px rgba(210,10,10,.5)!important;
}
""",
    },
    "ufc": {
        "label": "UFC Padrão",
        "accent": "#D20A0A", "accent_bright": "#FF1A1A", "accent_dark": "#8a0606",
        "gold": "#FFD700", "gold_bright": "#FFE552", "gold_dark": "#c9a300",
        "bg": "#000000", "bg_dark": "#050505", "surface": "#0e0e0e", "surface_2": "#181818",
        "border": "#2a2a2a", "text": "#ffffff", "muted": "#8a8a8a",
        "hero_glow": "rgba(210,10,10,.35)",
        "hero_bg": "linear-gradient(180deg,#0a0a0a 0%,#000 100%)",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "UFC", "ghost_r_size": "12rem", "ghost_r_op": ".12",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Ultimate Fighting Championship",
        "title_a": "Bolão", "title_b": "UFC",
        "title_sub": "UVR · Friendly Edition",
        "subtitle": "Quem cravar mais leva a glória",
        "badge": "It's Time!",
        "venue": "", "date": "",
        "extra_css": "",
    },
    "dwcs": {
        "label": "Contender Series (DWCS)",
        "accent": "#2AB6E3", "accent_bright": "#4fcaf0", "accent_dark": "#1a8ab0",
        "gold": "#2AB6E3", "gold_bright": "#4fcaf0", "gold_dark": "#1a8ab0",
        "bg": "#1a1a1a", "bg_dark": "#0f0f0f", "surface": "#1e1e1e", "surface_2": "#252525",
        "border": "#333333", "text": "#ffffff", "muted": "#8a8a8a",
        "hero_glow": "rgba(42,182,227,.10)",
        "hero_bg": "linear-gradient(180deg,#1a1a1a 0%,#141414 100%)",
        "ghost_l": "D", "ghost_l_size": "11rem", "ghost_l_op": ".12",
        "ghost_r": "W", "ghost_r_size": "11rem", "ghost_r_op": ".12",
        "ghost_c": "CS", "ghost_c_size": "9rem", "ghost_c_op": ".10",
        "brand": "Dana White's",
        "title_a": "Contender", "title_b": "Series",
        "title_sub": "Bolão UVR",
        "subtitle": "Fight For Your UFC Contract",
        "badge": "Tuesday Night Fights",
        "venue": "Meta APEX · Las Vegas, NV", "date": "Temporada 10",
        "extra_css": "",
    },
    "noche": {
        "label": "Noche UFC (M\u00e9xico)",
        "accent": "#B3323C", "accent_bright": "#D94452", "accent_dark": "#7A1F27",
        "gold": "#E8A33D", "gold_bright": "#F5C46A", "gold_dark": "#A8701F",
        "bg": "#140D07", "bg_dark": "#0A0604", "surface": "#1E140C", "surface_2": "#281B10",
        "border": "#4A3520", "text": "#F5E6C8", "muted": "#A08C6E",
        "hero_glow": "rgba(232,163,61,.12)",
        "hero_bg": "transparent",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "", "ghost_r_size": "0", "ghost_r_op": "0",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "La Pelea",
        "title_a": "Noche", "title_b": "UFC",
        "title_sub": "Bol\u00e3o UVR",
        "subtitle": "Viva la pelea",
        "badge": "Edici\u00f3n Especial",
        "venue": "", "date": "",
        "hero_art": HERO_NOCHE, "hero_art_h": 480,
        "extra_css": """
/* ═══ NOCHE UFC — o hero é SVG (HERO_NOCHE); aqui só o resto da página ═══ */
.event-info{
  background:linear-gradient(180deg,#1E140C,#140D07);
  border:2px solid #E8A33D;
  border-radius:0;
  clip-path:polygon(14px 0, calc(100% - 14px) 0, 100% 14px, 100% calc(100% - 14px),
                    calc(100% - 14px) 100%, 14px 100%, 0 calc(100% - 14px), 0 14px);
}
.event-info .venue{color:#E8A33D; letter-spacing:.3em}
.event-info .date{color:#F7EAD0}

/* abas e títulos em ouro sobre marrom */
[data-testid="stTabs"] button[role="tab"][aria-selected="true"]{
  color:#E8A33D; border-bottom-color:#E8A33D;
}
.section-title{color:#F7EAD0; border-bottom-color:#E8A33D}
.admin-section{color:#E8A33D}

/* cards de luta com canto chanfrado, sem arredondado */
.fight-card{
  border-radius:0;
  clip-path:polygon(11px 0, 100% 0, 100% calc(100% - 11px), calc(100% - 11px) 100%, 0 100%, 0 11px);
}
.fight-tag{border-radius:0}

/* ranking: cabeçalho creme sobre marrom */
.rank-table th{background:#241708; color:#E8A33D; border-bottom-color:#E8A33D}
.rank-table tr.top-1 td{color:#F5C46A; background:rgba(232,163,61,.07)}

/* botões: creme com borda de ouro, igual ao pôster */
div[data-testid="stButton"]>button{
  background:linear-gradient(180deg,#FBF1DC,#E8D5AE)!important;
  color:#1A1008!important;
  border:2px solid #E8A33D!important;
  border-radius:0!important;
  font-family:'Anton',sans-serif!important;
  letter-spacing:.22em!important;
}
div[data-testid="stButton"]>button:hover{
  background:linear-gradient(180deg,#fff8e8,#F2E2C2)!important;
  box-shadow:0 4px 20px rgba(232,163,61,.45)!important;
}
""",
    },
    "numbered": {
        "label": "Evento Numerado (Dourado)",
        "accent": "#D20A0A", "accent_bright": "#FF1A1A", "accent_dark": "#8a0606",
        "gold": "#D4AF37", "gold_bright": "#F4D45C", "gold_dark": "#9C7A1E",
        "bg": "#000000", "bg_dark": "#050505", "surface": "#0c0c0c", "surface_2": "#151310",
        "border": "#2a2418", "text": "#ffffff", "muted": "#8f8878",
        "hero_glow": "rgba(212,175,55,.22)",
        "hero_bg": "linear-gradient(180deg,#0d0b06 0%,#000 100%)",
        "ghost_l": "🏆", "ghost_l_size": "11rem", "ghost_l_op": ".06",
        "ghost_r": "★", "ghost_r_size": "11rem", "ghost_r_op": ".07",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Championship Night",
        "title_a": "Bolão", "title_b": "UFC",
        "title_sub": "UVR · Championship Edition",
        "subtitle": "Cinturão em jogo",
        "badge": "Title Fight",
        "venue": "", "date": "",
        "hero_art": HERO_NUMBERED, "hero_art_h": 470,
        "extra_css": """
/* ═══ EVENTO NUMERADO — o hero é SVG (HERO_NUMBERED); aqui o resto da página ═══ */
.event-info{
  background:linear-gradient(180deg,#141008,#090704);
  border:1px solid var(--gold-dark);
  border-radius:0;
  clip-path:polygon(13px 0, calc(100% - 13px) 0, 100% 13px, 100% calc(100% - 13px),
                    calc(100% - 13px) 100%, 13px 100%, 0 calc(100% - 13px), 0 13px);
  box-shadow:inset 0 0 0 1px rgba(244,212,92,.14);
}
.event-info .venue{color:var(--gold-bright); letter-spacing:.32em}
.event-info .date{color:#F2E2B0}

/* abas e títulos em ouro */
[data-testid="stTabs"] button[role="tab"][aria-selected="true"]{
  color:var(--gold-bright); border-bottom-color:var(--gold);
}
.section-title{
  color:#F6EDD2; border-bottom-color:var(--gold-dark);
  letter-spacing:.14em;
}
.section-title::after{
  content:""; display:block; width:54px; height:2px; margin-top:7px;
  background:linear-gradient(90deg,var(--gold-bright),transparent);
}
.admin-section{color:var(--gold-bright)}

/* cards de luta: canto chanfrado + fio de ouro */
.fight-card{
  border-radius:0;
  border-color:#2E2616;
  clip-path:polygon(12px 0, 100% 0, 100% calc(100% - 12px), calc(100% - 12px) 100%, 0 100%, 0 12px);
  box-shadow:inset 0 1px 0 rgba(244,212,92,.10);
}
.fight-card:hover{border-color:var(--gold-dark)}
.fight-tag{
  border-radius:0; letter-spacing:.2em;
  background:linear-gradient(180deg,#F4D45C,#9C7A1E); color:#140F05;
}

/* ranking com cabeçalho de placa dourada */
.rank-table th{
  background:linear-gradient(180deg,#1C1709,#120E06);
  color:var(--gold-bright); border-bottom-color:var(--gold-dark);
  letter-spacing:.16em;
}
.rank-table tr.top-1 td{
  color:#FBEFC6; background:rgba(212,175,55,.09);
  box-shadow:inset 3px 0 0 var(--gold);
}

/* botões: ouro escovado */
div[data-testid="stButton"]>button{
  background:linear-gradient(180deg,#F7DC78,#C9A32E 58%,#8A6A14)!important;
  color:#140F05!important;
  border:1px solid #6E5410!important;
  border-radius:0!important;
  font-family:'Anton',sans-serif!important;
  letter-spacing:.2em!important;
  text-shadow:0 1px 0 rgba(255,251,232,.45)!important;
  clip-path:polygon(9px 0,100% 0,calc(100% - 9px) 100%,0 100%);
}
div[data-testid="stButton"]>button:hover{
  background:linear-gradient(180deg,#FFF3C4,#E0BC46 58%,#9C7A1E)!important;
  box-shadow:0 4px 22px rgba(212,175,55,.42)!important;
}
""",
    },
    "cinturao": {
        "label": "Evento Numerado · Cinturão",
        # o "vermelho" do app vira ouro neste tema; vermelho de verdade só em
        # detalhes (costura e rubi do hero, tag da luta principal)
        "accent": "#C9A13A", "accent_bright": "#E8C766", "accent_dark": "#8C6A1C",
        "gold": "#D4AF37", "gold_bright": "#F4D45C", "gold_dark": "#9C7A1E",
        "bg": "#080706", "bg_dark": "#080706", "surface": "#100E0B", "surface_2": "#17140F",
        "border": "#2A2418", "text": "#ffffff", "muted": "#8F8878",
        "hero_glow": "rgba(0,0,0,0)",
        "hero_bg": "#080706",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "", "ghost_r_size": "0", "ghost_r_op": "0",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Ultimate Fighting Championship",
        "title_a": "Cada luta", "title_b": "conta",
        "title_sub": "Bolão UVR",
        "subtitle": "Quem cravar mais leva a noite",
        "badge": "Title Fight",
        "venue": "", "date": "",
        "hero_art": HERO_CINTURAO, "hero_art_h": 440,
        "hero_full": True,
        # card escolhido (palpite e bônus) em ouro em vez de vermelho
        "sel_a": "rgba(212,175,55,.17)", "sel_b": "rgba(140,106,28,.06)",
        "sel_glow": "rgba(212,175,55,.26)", "sel_leg": "#E8C766",
        "extra_css": """
/* ═══ CINTURÃO — hero é SVG (HERO_CINTURAO); preto + ouro, vermelho só no detalhe ═══ */
html,body,[data-testid="stAppViewContainer"]{background:#080706!important}

/* abas: no Streamlit 1.65 são div[data-testid=stTab] + SelectionIndicator */
[data-testid="stTab"][aria-selected="true"],[data-testid="stTab"][aria-selected="true"] p{
  color:var(--gold-bright)!important;
}
[data-testid="stTabs"] .react-aria-SelectionIndicator{background:var(--gold)!important}
.section-title{
  color:#F6EDD2; letter-spacing:.14em;
  border-bottom:none!important; padding-bottom:0!important;
}
.section-title::after{
  content:""; display:block; width:48px; height:2px; margin-top:8px;
  background:linear-gradient(90deg,var(--gold-bright),var(--gold-dark));
}
.admin-section{color:var(--gold-bright)}

/* tags do palpite: ouro; a luta principal (de cinturão) em vermelho */
.pick-tag{background:linear-gradient(180deg,#F2D27A,#B8902E)!important;color:#140F05!important}
.pick-tag.main{background:#B3121B!important;color:#fff!important}
.pick-tag.co-main{background:transparent!important;color:var(--gold-bright)!important;
  box-shadow:inset 0 0 0 1px var(--gold-dark)}
.pick-tag.prelim{background:#1C1912!important;color:var(--muted)!important}
/* check do card escolhido: escuro sobre ouro (branco some) */
[class*="st-key-pk"] div[data-testid="stButton"]>button::after{color:#140F05!important}

.rank-table th{
  background:linear-gradient(180deg,#1C1709,#120E06);
  color:var(--gold-bright); border-bottom-color:var(--gold-dark); letter-spacing:.16em;
}
.rank-table tr.top-1 td{
  color:#FBEFC6; background:rgba(212,175,55,.09); box-shadow:inset 3px 0 0 var(--gold);
}

/* botões de ação: ouro escovado */
div[data-testid="stButton"]>button{
  background:linear-gradient(180deg,#F7DC78,#C9A32E 58%,#8A6A14)!important;
  color:#140F05!important; border:1px solid #6E5410!important; border-radius:0!important;
  font-family:'Anton',sans-serif!important; letter-spacing:.2em!important;
  text-shadow:0 1px 0 rgba(255,251,232,.45)!important;
  clip-path:polygon(9px 0,100% 0,calc(100% - 9px) 100%,0 100%);
}
div[data-testid="stButton"]>button:hover{
  background:linear-gradient(180deg,#FFF3C4,#E0BC46 58%,#9C7A1E)!important;
  box-shadow:0 4px 22px rgba(212,175,55,.42)!important;
}
""",
    },
    "ouro": {
        "label": "Evento Numerado · Ouro",
        # mesmo hero do Cinturão (faixa preta); a página vira a placa de ouro.
        # Preto marca o que foi escolhido. Ouro fosco, sem brilho: menos é mais.
        "accent": "#1A1408", "accent_bright": "#0B0906", "accent_dark": "#000000",
        "gold": "#D4AF37", "gold_bright": "#F4D45C", "gold_dark": "#9C7A1E",
        "bg": "#B8933C", "bg_dark": "#9A7629", "surface": "#100E0B", "surface_2": "#17140F",
        "border": "rgba(42,30,6,.30)", "text": "#ffffff", "muted": "#5A4718",
        "hero_glow": "rgba(0,0,0,0)",
        "hero_bg": "#080706",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "", "ghost_r_size": "0", "ghost_r_op": "0",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Ultimate Fighting Championship",
        "title_a": "Cada luta", "title_b": "conta",
        "title_sub": "Bolão UVR",
        "subtitle": "Quem cravar mais leva a noite",
        "badge": "Title Fight",
        "venue": "", "date": "",
        "hero_art": HERO_CINTURAO, "hero_art_h": 440,
        "hero_full": True,
        "sel_a": "#17140F", "sel_b": "#070605",
        "sel_glow": "rgba(40,28,4,.45)", "sel_leg": "#E8C766",
        # card solto: ouro um tom mais claro, texto escuro; escolhido: placa preta
        "pick": {
            "borda": "rgba(42,30,6,.28)", "borda_sel": "#0B0906",
            "foto_bd": "rgba(42,30,6,.45)", "foto_bd_sel": "#E8C766",
            "txt": "#2A1F08", "txt_sel": "#F6E7B8", "bx_txt": "#2A1F08",
            "fundo": "linear-gradient(180deg,rgba(255,236,180,.22),rgba(255,236,180,.08))",
            "fundo_sel": "linear-gradient(180deg,#1A1610,#070605)",
            "glow_sel": "0 12px 26px -8px rgba(30,20,2,.65)",
            "chk": "linear-gradient(180deg,#F4D45C,#B8902E)", "chk_txt": "#140F05",
            "rec": "#5A4718", "rec_sel": "#C9B27A", "hover": "#2A1F08",
            "foto_vazia": "#2A2216", "ini": "#C9B27A",
            # vermelho escuro no ouro (o vivo some); no card preto, o vivo
            "idade": "#8E1414", "idade_sel": "#FF5A5F",
        },
        "extra_css": """
/* ═══ OURO — hero preto (HERO_CINTURAO) sobre página de ouro fosco ═══ */
/* ouro escovado: degradê suave + fios horizontais quase invisíveis */
html,body,[data-testid="stAppViewContainer"]{
  background:
    repeating-linear-gradient(0deg,rgba(255,255,255,.035) 0 1px,transparent 1px 3px),
    radial-gradient(120% 60% at 50% 0%,rgba(255,232,160,.30),transparent 70%),
    linear-gradient(180deg,#C29C45 0%,#B48F3A 50%,#A6822F 100%)!important;
}
/* faixa preta do hero assenta sobre a placa, com sombra curta */
div[data-testid="stElementContainer"]:has(.fn-hero-mark)+div[data-testid="stElementContainer"]{
  position:relative;z-index:1;box-shadow:0 1px 0 #6E5418,0 16px 28px -14px rgba(0,0,0,.7)}

/* texto direto sobre o ouro: escuro */
[data-testid="stMain"] [data-testid="stMarkdownContainer"],
[data-testid="stMain"] [data-testid="stCaptionContainer"],
[data-testid="stMain"] [data-testid="stWidgetLabel"] p{color:#1F1706}
/* ...menos dentro dos botões, que têm cor própria */
[data-testid="stMain"] button [data-testid="stMarkdownContainer"]{color:inherit}

/* abas */
[data-testid="stTab"] p{color:#5A4718!important}
[data-testid="stTab"][aria-selected="true"] p{color:#0B0906!important}
[data-testid="stTabs"] [role="tablist"]{border-bottom-color:rgba(42,30,6,.25)!important}
[data-testid="stTabs"] .react-aria-SelectionIndicator{background:#0B0906!important}

.section-title{
  color:#140F05!important; letter-spacing:.14em;
  border-bottom:none!important; padding-bottom:0!important;
}
.section-title::after{content:""; display:block; width:48px; height:2px; margin-top:8px; background:#140F05}
.admin-section{color:#140F05!important; border-bottom-color:rgba(42,30,6,.3)!important}
hr{border-top-color:#140F05!important; opacity:.25}

/* cabeçalho de cada luta */
.pick-tag{background:transparent!important;color:#2A1F08!important;box-shadow:inset 0 0 0 1px rgba(42,30,6,.45)}
.pick-tag.main{background:#0B0906!important;color:#E8C766!important;box-shadow:none}
.pick-tag.co-main{background:#0B0906!important;color:#F6E7B8!important;box-shadow:none}
.pick-tag.prelim{color:#5A4718!important;box-shadow:inset 0 0 0 1px rgba(42,30,6,.25)}
.pick-pts{color:#5A4718!important}
.pick-vs{color:#2A1F08!important;opacity:.45!important}

/* últimas lutas: chips e painel em preto (verde/vermelho somem no ouro) */
.hx-b{background:#0B0906!important;border-color:transparent!important}
.hx-btn{color:#2A1F08!important;border-color:rgba(42,30,6,.35)!important}
.hx summary:hover .hx-btn,.hx[open] .hx-btn{background:#0B0906!important;color:#F6E7B8!important;border-color:#0B0906!important}
.hx-col{background:linear-gradient(180deg,#17140F,#0B0906)!important;border-color:#0B0906!important}
.hx-row+.hx-row{border-top-color:rgba(232,199,102,.12)!important}
.hx-nm{color:#C9B27A!important}
.hx-met,.hx-sem{color:#9C8A5E!important}

/* campos: placa preta com fio de ouro */
div[data-testid="stTextInput"] input,[data-baseweb="input"] input,
[data-baseweb="select"] > div,div[data-testid="stNumberInput"] input{
  background:#0E0C09!important;border-color:#0E0C09!important;color:#F6E7B8!important}
div[data-testid="stTextInput"] input::placeholder{color:#7D6C45!important}
div[data-testid="stTextInput"] input:focus,[data-baseweb="input"] input:focus{
  border-color:#E8C766!important;box-shadow:none!important}

.bx-tit span{color:#E8C766!important}
.bx-tit{color:#C9B27A!important}
/* painel do bônus em preto; chip escolhido em ouro */
div[data-testid="stPopoverBody"]{background:#0E0C09!important;border:1px solid #2A2216!important}
div[data-testid="stPopoverBody"] button[data-variant="pills"]{
  background:transparent!important;color:#E9DDBB!important;border:1px solid #3A3020!important}
div[data-testid="stPopoverBody"] button[data-variant="pills"][aria-checked="true"]{
  background:linear-gradient(180deg,#F2D27A,#B8902E)!important;color:#140F05!important;border-color:#B8902E!important}
div[data-testid="stPopoverBody"] button[data-variant="pills"] *{color:inherit!important}

.rank-table{background:#0E0C09!important;border-color:#0B0906!important}
.rank-table th{
  background:#0B0906!important; color:#E8C766!important; border-bottom:1px solid #6E5418!important; letter-spacing:.16em;
}
.rank-table td{border-bottom-color:#1F1A10!important}
/* VAR: o "vermelho" do tema é quase preto; o escolhido vai em ouro forte */
.rank-table td.var-pick{color:#F4D45C!important;font-weight:700!important}
.rank-table tr.top-1 td{color:#FBEFC6; background:rgba(212,175,55,.10); box-shadow:inset 3px 0 0 var(--gold)}
[data-testid="stAlert"]{border-left-color:#E8C766!important}

/* botões de ação: pretos, letra de ouro (o inverso da página) */
div[data-testid="stButton"]>button{
  background:#0B0906!important;
  color:#E8C766!important; border:1px solid #0B0906!important; border-radius:0!important;
  font-family:'Anton',sans-serif!important; letter-spacing:.2em!important;
  clip-path:polygon(9px 0,100% 0,calc(100% - 9px) 100%,0 100%);
}
div[data-testid="stButton"]>button:hover{
  background:#1E1A12!important; color:#F6E7B8!important;
  box-shadow:0 8px 20px -6px rgba(30,20,2,.6)!important;
}

/* pódio: 2º/3º em cartão ouro-claro (mesma linguagem dos cards de palpite);
   o preto marca só o campeão, igual ao card escolhido */
.podio-item{
  background:linear-gradient(180deg,rgba(255,236,180,.22),rgba(255,236,180,.08))!important;
  border-color:rgba(42,30,6,.28)!important;
}
.podio-nome{color:#2A1F08!important}
.podio-item.p2 .podio-pts,.podio-item.p3 .podio-pts{color:#5A4216!important}
.podio-ava{background:#17140F!important;color:#F6E7B8!important}
.podio-item.p1{
  background:linear-gradient(180deg,#1A1610,#070605)!important;
  border-color:#0B0906!important;
}
.podio-item.p1 .podio-nome{color:#F6E7B8!important}
.podio-item.p1 .podio-pts{color:#F4D45C!important}
.podio-item.p1 .podio-ava{border-color:#E8C766!important;
  box-shadow:0 0 0 3px rgba(232,199,102,.18)!important}

/* progresso: cartão ouro-claro com texto escuro, sem placa preta */
.rk-progress{
  background:linear-gradient(180deg,rgba(255,236,180,.22),rgba(255,236,180,.08))!important;
  border-color:rgba(42,30,6,.28)!important;
}
.rk-progress-txt{color:rgba(42,31,8,.72)!important}
.rk-progress-txt .rk-next{color:#6E4F0A!important}
.rk-bar{background:rgba(42,30,6,.22)!important}
.rk-bar-fill{background:linear-gradient(90deg,#8A6A16,#6E5418)!important}
""",
    },
    "especial": {
        "label": "Especial · UFC 335 · Cinturão BMF",
        # uma cor base só: azul-noite/elétrico em tudo. O "vermelho" e o "ouro" do
        # app viram tons do mesmo azul; o único dourado da página é o cinturão BMF
        # do hero (hero_especial), que assim vira o ponto de maior contraste.
        "accent": "#3D7BFF", "accent_bright": "#8FB3FF", "accent_dark": "#1B3F9E",
        "gold": "#5B8FFF", "gold_bright": "#A9C4FF", "gold_dark": "#2A5BD7",
        "bg": "#04060C", "bg_dark": "#04060C", "surface": "#0A0F1C", "surface_2": "#101729",
        "border": "#1A2440", "text": "#ffffff", "muted": "#8590A8",
        "hero_glow": "rgba(0,0,0,0)",
        "hero_bg": "#04060C",
        "ghost_l": "", "ghost_l_size": "0", "ghost_l_op": "0",
        "ghost_r": "", "ghost_r_size": "0", "ghost_r_op": "0",
        "ghost_c": "", "ghost_c_size": "0", "ghost_c_op": "0",
        "brand": "Ultimate Fighting Championship",
        "title_a": "Cinturão", "title_b": "BMF",
        "title_sub": "Bolão UVR",
        "subtitle": "Quem cravar mais leva a noite",
        "badge": "UFC 335",
        "venue": "", "date": "",
        "hero_art": hero_especial,
        "hero_info": {
            "evento": "UFC 335",
            "data": "12 dez · Las Vegas",
            "local": " · T-Mobile Arena",
            "kicker": "Valendo o cinturão",
            "titulo_html": 'O mais <em>duro</em> <span class="la">(lá ele)</span> do UFC',
            "sub_html": "Oliveira defende o <b>cinturão BMF</b> contra Diego Lopes. "
                        "No co-main, Poatan encara Pavlovich em cinco rounds.",
            "main_tag_html": '<span class="es">★</span> Valendo o BMF · 5 rounds',
            "co_tag": "Peso-pesado · 5 rounds",
        },
        "hero_full": True,
        "sel_a": "rgba(61,123,255,.18)", "sel_b": "rgba(27,63,158,.06)",
        "sel_glow": "rgba(61,123,255,.30)", "sel_leg": "#A9C4FF",
        "pick": {
            "borda_sel": "#3D7BFF", "foto_bd_sel": "#3D7BFF", "hover": "#8FB3FF",
            "glow_sel": "0 0 0 1px #3D7BFF,0 10px 30px rgba(61,123,255,.28)",
            "chk": "linear-gradient(135deg,#8FB3FF,#3D7BFF 55%,#1B3F9E)", "chk_txt": "#fff",
            "idade": "#8FB3FF", "idade_sel": "#C9DAFF",
        },
        "extra_css": """
/* ═══ ESPECIAL (UFC 335) — hero vem de hero_especial; tudo num azul só ═══ */
html,body,[data-testid="stAppViewContainer"]{background:#04060C!important}
[data-testid="stTab"] p{font-family:'Oswald',sans-serif!important;letter-spacing:.12em!important;text-transform:uppercase}
[data-testid="stTab"][aria-selected="true"],[data-testid="stTab"][aria-selected="true"] p{color:#8FB3FF!important}
[data-testid="stTabs"] .react-aria-SelectionIndicator{background:#3D7BFF!important;height:3px!important;
  box-shadow:0 0 12px rgba(61,123,255,.7)}
.section-title{color:#fff;letter-spacing:.1em;border-bottom:none!important;padding-bottom:0!important}
.section-title::after{content:"";display:block;width:52px;height:3px;margin-top:8px;
  background:linear-gradient(90deg,#3D7BFF,#8FB3FF)}
.admin-section{color:#8FB3FF}

.pick-tag{background:#101729!important;color:#B7BFD0!important;box-shadow:inset 0 0 0 1px #1F2B4D}
.pick-tag.main{background:#3D7BFF!important;color:#fff!important;box-shadow:0 0 14px rgba(61,123,255,.45)}
.pick-tag.co-main{background:transparent!important;color:#8FB3FF!important;box-shadow:inset 0 0 0 1px #3D7BFF}
.pick-tag.prelim{background:transparent!important;color:#8590A8!important}

.rank-table{border-color:#1A2440!important}
.rank-table th{background:#070B16!important;color:#8FB3FF!important;border-bottom:2px solid #3D7BFF!important;letter-spacing:.16em}
.rank-table td{border-bottom-color:#111A30!important}
.rank-table tr.top-1 td{color:#C9DAFF;background:rgba(61,123,255,.08);box-shadow:inset 3px 0 0 #3D7BFF}
.rank-table td.var-pick{color:#8FB3FF!important}

/* fichas V/D das últimas lutas: iguais às do hero (azul cheio = vitória) */
.hx-v{color:#fff!important;background:#3D7BFF!important;border-color:#3D7BFF!important}
.hx-d{color:#5D6780!important;background:transparent!important;border-color:rgba(143,179,255,.22)!important}
.hx-e,.hx-nc{color:#8590A8!important;background:transparent!important;border-color:rgba(143,179,255,.22)!important}

/* botões: azul com recorte diagonal */
div[data-testid="stButton"]>button{
  background:linear-gradient(180deg,#5B8FFF,#3D7BFF 55%,#2A5BD7)!important;
  color:#fff!important;border:none!important;border-radius:0!important;
  font-family:'Anton',sans-serif!important;letter-spacing:.2em!important;
  clip-path:polygon(10px 0,100% 0,calc(100% - 10px) 100%,0 100%);
}
div[data-testid="stButton"]>button:hover{background:#5B8FFF!important;box-shadow:0 6px 26px rgba(61,123,255,.5)!important}
div[data-testid="stTextInput"] input,[data-baseweb="input"] input{border-color:#1A2440!important}
div[data-testid="stTextInput"] input:focus{border-color:#3D7BFF!important;box-shadow:0 0 0 1px #3D7BFF!important}
""",
    },
}
_cfg_tema = {}
try:
    _cfg_tema = load_config()
except Exception:
    pass
TEMA_ATUAL = _cfg_tema.get("tema") if isinstance(_cfg_tema, dict) else None
if TEMA_ATUAL not in THEMES:
    TEMA_ATUAL = "dwcs"  # tema em produção hoje — fallback seguro até a migração rodar
T = THEMES[TEMA_ATUAL]



# ──────────────────────────────────────────────
# CSS — UFC genérico (preto + vermelho + dourado)
# ──────────────────────────────────────────────
# Hero de ponta a ponta (temas com "hero_full"): um marcador vem logo antes do
# iframe do hero; o iframe (irmão seguinte) sai da coluna de conteúdo e cola no
# topo da página. O hero termina na cor exata do fundo da página do tema.
_HERO_FULL_CSS = """
[data-testid="stMain"]{overflow-x:hidden}
div[data-testid="stElementContainer"]:has(.fn-hero-mark){display:none}
div[data-testid="stElementContainer"]:has(.fn-hero-mark)+div[data-testid="stElementContainer"]{
  width:100vw!important;max-width:100vw!important;
  margin-left:calc(50% - 50vw);margin-top:calc(-6rem - 16px)}
div[data-testid="stElementContainer"]:has(.fn-hero-mark)+div[data-testid="stElementContainer"] iframe{
  width:100%!important;display:block}
"""

_ROOT_VARS = f"""
:root{{
  --ufc-red:{T['accent']};
  --ufc-red-bright:{T['accent_bright']};
  --ufc-red-dark:{T['accent_dark']};
  --gold:{T['gold']};
  --gold-bright:{T['gold_bright']};
  --gold-dark:{T['gold_dark']};
  --bg:{T['bg']};
  --bg-dark:{T['bg_dark']};
  --surface:{T['surface']};
  --surface-2:{T['surface_2']};
  --border:{T['border']};
  --text:{T['text']};
  --muted:{T['muted']};
  /* fundo/brilho do card escolhido (palpite e bônus); tema pode trocar */
  --sel-a:{T.get('sel_a', 'rgba(210,10,10,.20)')};
  --sel-b:{T.get('sel_b', 'rgba(120,6,6,.10)')};
  --sel-glow:{T.get('sel_glow', 'rgba(210,10,10,.35)')};
  --sel-leg:{T.get('sel_leg', '#F2B8B8')};
  /* aliases */
  --mm-red:var(--ufc-red);
  --mm-purple:#0e0e0e;
  --mm-purple-dark:#050505;
  --mm-gold:var(--gold);
  --mm-gold-bright:var(--gold-bright);
  --dwcs-blue:var(--ufc-red);
  --dwcs-blue-bright:var(--ufc-red-bright);
  --border-blue:var(--border);
  --border-gold:var(--border);
  --gold-deep:var(--gold-dark);
  --gold-glow:rgba(255,215,0,.4);
}}

html,body,[data-testid="stAppViewContainer"]{{
  background:
    radial-gradient(ellipse at 20% 10%, {T['hero_glow']} 0%, transparent 55%),
    linear-gradient(180deg, {T['bg']} 0%, {T['bg_dark']} 100%) !important;
  color:var(--text)!important;
  font-family:'Inter',sans-serif;
}}
#MainMenu,footer,header{{visibility:hidden}}

/* ── HERO (dinâmico por tema) ── */
.nfx-hero{{
  position:relative;
  text-align:center;
  padding:2.8rem 1rem 2rem;
  background:{T['hero_bg']};
  border-bottom:none;
  margin:-1rem -1rem 1.2rem;
  overflow:hidden;
}}
.nfx-hero::before{{
  content:"{T['ghost_l']}";
  position:absolute;
  top:-20px; left:-15px;
  font-family:'Anton',sans-serif;
  font-size:{T['ghost_l_size']};
  color:var(--ufc-red);
  opacity:{T['ghost_l_op']};
  line-height:1;
  pointer-events:none;
}}
.nfx-hero::after{{
  content:"{T['ghost_r']}";
  position:absolute;
  top:-10px; right:-10px;
  font-family:'Anton',sans-serif;
  font-size:{T['ghost_r_size']};
  color:var(--ufc-red);
  opacity:{T['ghost_r_op']};
  line-height:1;
  pointer-events:none;
}}
.cs-bg{{
  position:absolute;
  bottom:-30px; right:20px;
  font-family:'Anton',sans-serif;
  font-size:{T['ghost_c_size']};
  color:var(--ufc-red);
  opacity:{T['ghost_c_op']};
  line-height:1;
  pointer-events:none;
  letter-spacing:-.05em;
}}

{_HERO_FULL_CSS if T.get('hero_full') else ''}
{T.get('extra_css','')}
"""

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Oswald:wght@400;500;600;700&family=Anton&family=Inter:wght@400;500;600&display=swap');
""" + _ROOT_VARS + """


/* ═══ Escolha clicável dos lutadores ═══ */
.pick-head{display:flex;align-items:center;gap:10px;margin:20px 0 8px}
.pick-tag{background:var(--ufc-red);color:#fff;font-family:'Oswald',sans-serif;
  font-size:10px;font-weight:700;letter-spacing:.18em;padding:4px 10px;border-radius:3px}
.pick-tag.main{background:var(--gold);color:#121212}
.pick-tag.co-main{background:var(--ufc-red-bright)}
.pick-tag.prelim{background:#2A313B;color:var(--muted)}
.pick-pts{color:var(--muted);font-size:10.5px;letter-spacing:.2em;font-weight:600}
.pick-vs{display:flex;align-items:center;justify-content:center;height:150px;
  font-family:'Anton',sans-serif;font-size:1.15rem;color:var(--muted);opacity:.65}
@media(max-width:640px){.pick-vs{font-size:.9rem}}

.nfx-brand{
  font-family:'Oswald',sans-serif;
  font-size:.85rem;
  letter-spacing:.35em;
  color:#fff;
  margin:0 0 .3rem;
  text-transform:uppercase;
  font-weight:600;
  position:relative;
  display:inline-block;
}
.nfx-brand::before, .nfx-brand::after{
  content:"";
  display:inline-block;
  width:35px; height:3px;
  background:var(--ufc-red);
  vertical-align:middle;
  margin:0 12px;
}
.nfx-title{
  font-family:'Anton',sans-serif;
  font-size:clamp(2.6rem, 9.5vw, 4.6rem);
  letter-spacing:.02em;
  color:var(--ufc-red);
  margin:.5rem 0 0;
  line-height:.95;
  text-transform:uppercase;
  position:relative;
}
.nfx-title.alt{color:#fff}
/* 2ª palavra do título em contorno vazado */
.nfx-title .outline{
  color:transparent;
  -webkit-text-stroke:2px var(--ufc-red);
  paint-order:stroke fill;
}
/* variante clara (usada no tema Fight Night) */
.nfx-title .light{color:var(--gold)}
.nfx-title-sub{
  display:block;
  font-family:'Oswald',sans-serif;
  font-size:.32em;
  letter-spacing:.35em;
  color:#fff;
  margin-top:.6rem;
  font-weight:500;
  opacity:.85;
}
.nfx-mainevent{
  display:flex;
  align-items:center;
  justify-content:center;
  gap:.5rem;
  margin:1.1rem 0 .3rem;
  flex-wrap:wrap;
  position:relative;
}
.fighter-name{
  font-family:'Anton',sans-serif;
  font-size:clamp(1.2rem, 4.5vw, 1.8rem);
  letter-spacing:.02em;
  text-transform:uppercase;
  line-height:1;
  padding:.3rem .8rem;
  color:#fff;
}
.fighter-name.champ{border-left:3px solid var(--ufc-red)}
.fighter-name.chall{border-right:3px solid var(--ufc-red)}
.fighter-name small{
  display:block;
  font-family:'Oswald',sans-serif;
  font-size:.45em;
  letter-spacing:.28em;
  margin-top:.25em;
  font-weight:400;
  color:var(--muted);
}
.vs-crown{
  font-family:'Anton',sans-serif;
  font-size:1.1rem;
  color:var(--ufc-red-bright);
  letter-spacing:.1em;
  padding:0 .3rem;
}
.nfx-subtitle{
  font-family:'Oswald',sans-serif;
  font-size:.95rem;
  letter-spacing:.2em;
  color:var(--muted);
  margin:.8rem 0 0;
  text-transform:uppercase;
  position:relative;
}
.nfx-badge{
  display:inline-block;
  font-family:'Oswald',sans-serif;
  font-size:.72rem;
  letter-spacing:.25em;
  padding:6px 18px;
  background:var(--ufc-red);
  color:#000;
  margin-top:1rem;
  text-transform:uppercase;
  font-weight:700;
  position:relative;
}

/* Info do evento */
.event-info{
  background:var(--surface);
  border:1px solid var(--border);
  border-left:4px solid var(--ufc-red);
  border-radius:3px;
  padding:1rem;
  margin-bottom:1.2rem;
  text-align:center;
  font-family:'Oswald',sans-serif;
  letter-spacing:.08em;
}
.event-info .venue{color:var(--muted); font-size:.8rem; text-transform:uppercase; letter-spacing:.25em; font-weight:600}
.event-info .date{color:#fff; font-size:1.1rem; margin-top:.35rem; font-family:'Anton',sans-serif; letter-spacing:.05em}

/* TABS */
[data-testid="stTabs"] [role="tablist"]{
  gap:0;
  border-bottom:1px solid var(--border);
  background:transparent;
}
[data-testid="stTabs"] button[role="tab"]{
  background:transparent;
  color:var(--muted);
  border:none;
  border-bottom:3px solid transparent;
  border-radius:0;
  font-family:'Oswald',sans-serif;
  font-weight:500;
  letter-spacing:.14em;
  text-transform:uppercase;
  padding:.7rem 1.2rem;
  transition:all .2s;
}
[data-testid="stTabs"] button[role="tab"]:hover{color:#fff}
[data-testid="stTabs"] button[role="tab"][aria-selected="true"]{
  color:#fff;
  border-bottom-color:var(--ufc-red);
  background:transparent;
}

/* CARDS de luta */
.fight-card{
  background:linear-gradient(135deg, var(--surface) 0%, var(--surface-2) 100%);
  border:1px solid var(--border);
  border-left:4px solid var(--ufc-red);
  border-radius:4px;
  padding:1rem 1.2rem;
  margin-bottom:.85rem;
  position:relative;
  overflow:hidden;
  transition:transform .15s, border-color .15s, box-shadow .15s;
}
.fight-card:hover{
  transform:translateX(2px);
  border-left-color:var(--gold);
  box-shadow:0 0 18px rgba(42,182,227,.2);
}
.fight-card.main{
  border:1px solid var(--gold);
  border-left:5px solid var(--gold);
  background:linear-gradient(135deg, #10222b 0%, #14181c 100%);
  box-shadow:0 0 25px rgba(42,182,227,.22);
  padding:1.15rem;
}
.fight-card.co-main{
  border-left-color:var(--gold-dark);
  background:linear-gradient(135deg, #14202a 0%, #171b1f 100%);
  border-color:#2a3a44;
}

.fight-tag{
  display:inline-block;
  font-family:'Oswald',sans-serif;
  font-size:.65rem;
  font-weight:700;
  letter-spacing:.22em;
  padding:3px 10px;
  background:var(--ufc-red);
  color:#fff;
  margin-bottom:.6rem;
  text-transform:uppercase;
}
.fight-tag.main{background:var(--gold); color:#000; font-weight:900}
.fight-tag.co-main{background:var(--gold-dark); color:#000; font-weight:900}
.fight-tag.prelim{background:transparent; color:var(--muted); border:1px solid var(--border)}

.fight-vs{
  font-family:'Anton',sans-serif;
  font-size:1.45rem;
  letter-spacing:.02em;
  color:#fff;
  line-height:1.2;
  text-transform:uppercase;
}
.fight-vs .vs{color:var(--ufc-red-bright); margin:0 .4em; font-size:.9em}
.fight-card.main .fight-vs{font-size:1.55rem}
.fight-card.main .fight-vs .vs,
.fight-card.co-main .fight-vs .vs{color:var(--gold)}

/* ── Avatares circulares ── */
.fight-row{
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:8px;
  margin-top:.2rem;
}
.fighter-block{
  display:flex;
  flex-direction:column;
  align-items:center;
  flex:1;
  min-width:0;
}
.fighter-avatar{
  width:74px; height:74px;
  border-radius:50%;
  overflow:hidden;
  border:3px solid var(--ufc-red);
  background:#141414;
  display:flex;
  align-items:center;
  justify-content:center;
  flex-shrink:0;
}
.fighter-avatar img{
  width:100%; height:100%;
  object-fit:cover;
  object-position:center top;
  display:block;
}
.av-ini{
  font-family:'Anton',sans-serif;
  font-size:1.5rem;
  color:var(--muted);
  letter-spacing:.02em;
}
.fighter-label{
  font-family:'Anton',sans-serif;
  font-size:.92rem;
  letter-spacing:.02em;
  color:#fff;
  text-transform:uppercase;
  margin-top:.5rem;
  text-align:center;
  line-height:1.15;
  word-break:break-word;
}
.fight-vs-mid{
  flex-shrink:0;
  padding:0 4px;
  margin-bottom:1.6rem;
}
.fight-vs-mid .vs{
  font-family:'Anton',sans-serif;
  font-size:1rem;
  color:var(--ufc-red-bright);
  letter-spacing:.06em;
}
.fight-card.main .fight-vs-mid .vs,
.fight-card.co-main .fight-vs-mid .vs{color:var(--gold)}
.fight-card.main .fighter-avatar{width:84px; height:84px}
.fight-card.main .fighter-label{font-size:1rem}

/* RANKING */
.rank-table{width:100%; border-collapse:collapse; background:var(--surface); border:1px solid var(--border)}
.rank-table th{
  font-family:'Oswald',sans-serif;
  font-size:.75rem;
  letter-spacing:.18em;
  color:var(--muted);
  border-bottom:2px solid var(--ufc-red);
  padding:.7rem .5rem;
  text-align:left;
  text-transform:uppercase;
  background:var(--surface-2);
}
.rank-table td{
  padding:.7rem .5rem;
  border-bottom:1px solid #1a1a1a;
  font-family:'Inter',sans-serif;
  color:var(--text);
}
.rank-table tr:last-child td{border-bottom:none}
.rank-table tr.top-1 td{color:#FFD700; font-weight:700; background:rgba(255,215,0,.05)}
.rank-table tr.top-2 td{color:#c0c0c0; font-weight:600}
.rank-table tr.top-3 td{color:#cd7f32; font-weight:600}
.rank-table tr:hover td{background:rgba(42,182,227,.07)}
/* VAR: lutador escolhido pelo participante */
.rank-table td.var-pick{font-weight:600;color:var(--mm-red)}
/* só a posição do ranking não quebra linha; as outras tabelas (VAR, admin) quebram */
.rank-table td.rk-pos{white-space:nowrap}
/* celular estreito: a tabela tem que caber, o tema esconde o scroll lateral */
@media (max-width:400px){
  .rank-table th,.rank-table td{padding:.6rem .35rem}
  .rank-table th{letter-spacing:.06em}
}
.rank-table td.rk-bonus{text-align:center; color:var(--muted)}
.rank-table td.rk-bonus.on{color:var(--gold); font-weight:700}

/* ── Progresso do evento (aba Ranking): placa, pra ler em qualquer tema ── */
.rk-progress{background:var(--surface); border:1px solid var(--border); border-radius:4px;
  padding:.55rem .7rem .65rem; margin:.2rem 0 1rem}
.rk-progress-txt{display:flex; justify-content:space-between; align-items:baseline; gap:.8rem;
  font-family:'Oswald',sans-serif; font-size:.72rem; letter-spacing:.14em;
  text-transform:uppercase; color:rgba(255,255,255,.55); margin-bottom:.4rem}
.rk-progress-txt span:first-child{white-space:nowrap}
.rk-progress-txt .rk-next{color:var(--gold); text-align:right; min-width:0;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.rk-bar{height:3px; background:rgba(255,255,255,.14); border-radius:2px; overflow:hidden}
.rk-bar-fill{height:100%; background:linear-gradient(90deg,var(--gold-dark),var(--gold)); border-radius:2px}

/* ── Pódio top 3: 2º · 1º · 3º ── */
.podio{display:flex; align-items:flex-end; justify-content:center; gap:.6rem; margin:0 0 1.1rem}
.podio-item{flex:1; min-width:0; text-align:center; padding:.6rem .3rem .7rem;
  background:var(--surface); border:1px solid var(--border); border-radius:4px}
.podio-ava{position:relative; margin:0 auto .5rem; border-radius:50%;
  background:var(--surface-2); border:2px solid var(--border);
  font-family:'Anton',sans-serif; color:var(--text);
  display:flex; align-items:center; justify-content:center}
.podio-medal{position:absolute; bottom:-7px; right:-7px; font-size:1.05rem; line-height:1;
  filter:drop-shadow(0 2px 3px rgba(0,0,0,.5))}
.podio-nome{font-family:'Oswald',sans-serif; font-size:.78rem; letter-spacing:.06em;
  text-transform:uppercase; color:var(--text); padding:0 .15rem;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.podio-pts{font-family:'Bebas Neue',sans-serif; font-size:1.05rem; color:var(--gold); margin-top:.1rem}
.podio-item.p1{padding-top:.9rem; padding-bottom:.9rem; border-color:var(--gold-dark)}
.podio-item.p1 .podio-ava{width:72px; height:72px; font-size:1.5rem; border-color:var(--gold);
  box-shadow:0 0 16px var(--gold-glow)}
.podio-item.p1 .podio-nome{color:var(--gold-bright)}
.podio-item.p1 .podio-pts{font-size:1.25rem}
.podio-item.p2 .podio-ava{width:54px; height:54px; font-size:1.1rem; border-color:#c0c0c0}
.podio-item.p3 .podio-ava{width:54px; height:54px; font-size:1.1rem; border-color:#cd7f32}
.podio-item.p2 .podio-pts{color:#c0c0c0}
.podio-item.p3 .podio-pts{color:#cd7f32}

/* INPUTS */
div[data-testid="stTextInput"] input,
div[data-testid="stTextArea"] textarea,
div[data-testid="stSelectbox"] select,
[data-baseweb="select"] > div,
[data-baseweb="input"] input,
div[data-testid="stNumberInput"] input{
  background:var(--surface)!important;
  color:var(--text)!important;
  border:1px solid var(--border)!important;
  border-radius:3px!important;
  font-family:'Inter',sans-serif!important;
}
div[data-testid="stTextInput"] input:focus,
[data-baseweb="input"] input:focus{
  border-color:var(--ufc-red)!important;
  box-shadow:0 0 0 2px rgba(42,182,227,.25)!important;
}

/* Dropdowns abertos */
[data-baseweb="popover"],
[data-baseweb="menu"],
ul[role="listbox"]{
  background:var(--surface)!important;
  border:1px solid var(--ufc-red)!important;
  box-shadow:0 4px 25px rgba(0,0,0,.8)!important;
}
[data-baseweb="popover"] *,
[data-baseweb="menu"] *,
ul[role="listbox"] *{
  background:transparent!important;
  color:var(--text)!important;
  font-family:'Inter',sans-serif!important;
}
li[role="option"]{background:transparent!important; color:var(--text)!important; padding:.5rem .8rem!important}
li[role="option"]:hover,
li[role="option"][aria-selected="true"]{
  background:rgba(42,182,227,.2)!important;
  color:#fff!important;
}

/* botão de download: os temas só estilizam o stButton, e sem isto ele fica branco no branco */
div[data-testid="stDownloadButton"]>button{
  width:100%; background:var(--surface)!important; border:1px solid var(--gold-dark)!important;
  border-radius:6px!important; padding:.75rem 1rem!important;
}
div[data-testid="stDownloadButton"]>button,
div[data-testid="stDownloadButton"]>button p{
  color:var(--gold-bright)!important; font-family:'Oswald',sans-serif!important;
  font-weight:600!important; letter-spacing:.12em!important;
}

/* BOTÕES */
div[data-testid="stButton"]>button{
  background:var(--ufc-red)!important;
  color:#000!important;
  border:none!important;
  border-radius:3px!important;
  font-family:'Oswald',sans-serif!important;
  font-size:1rem!important;
  font-weight:700!important;
  letter-spacing:.15em!important;
  text-transform:uppercase!important;
  width:100%;
  padding:.8rem 1rem!important;
  transition:all .2s!important;
}
div[data-testid="stButton"]>button:hover{
  background:var(--ufc-red-bright)!important;
  transform:translateY(-1px);
  box-shadow:0 4px 22px rgba(42,182,227,.5)!important;
}

/* RADIO buttons */
div[data-testid="stRadio"] > div{gap:.5rem}
div[data-testid="stRadio"] label{
  background:var(--surface);
  border:1px solid var(--border);
  border-radius:3px;
  padding:.55rem 1rem;
  transition:all .2s;
}
div[data-testid="stRadio"] label:hover{
  border-color:var(--ufc-red);
  background:rgba(42,182,227,.05);
}

hr{border:none; border-top:1px solid var(--ufc-red)!important; margin:1.7rem 0!important; opacity:.35}

.section-title{
  font-family:'Anton',sans-serif;
  font-size:1.4rem;
  letter-spacing:.1em;
  color:#fff;
  margin:1.5rem 0 .8rem;
  padding-bottom:.4rem;
  border-bottom:3px solid var(--ufc-red);
  display:inline-block;
  text-transform:uppercase;
}
.admin-section{
  font-family:'Anton',sans-serif;
  font-size:1.15rem;
  letter-spacing:.1em;
  color:var(--ufc-red-bright);
  margin:1.5rem 0 .5rem;
  padding-bottom:.3rem;
  border-bottom:1px solid var(--border);
  text-transform:uppercase;
}

/* Dataframes */
[data-testid="stDataFrame"], [data-testid="stDataFrame"] *{
  background:var(--surface)!important;
  color:var(--text)!important;
}
[data-testid="stDataFrame"] th{
  background:var(--surface-2)!important;
  color:var(--muted)!important;
  font-family:'Oswald',sans-serif!important;
}

/* Expanders — desde o Streamlit 1.67 o <details> interno traz borda clara própria */
[data-testid="stExpander"]{
  border:1px solid var(--border)!important;
  border-radius:3px!important;
  background:var(--surface)!important;
}
[data-testid="stExpander"] details{border:none!important}
[data-testid="stExpander"] summary{
  font-family:'Oswald',sans-serif!important;
  letter-spacing:.1em;
  color:#fff!important;
}

/* Alerts — desde o Streamlit 1.67 o stAlertContainer (interno) pinta o fundo
   claro padrão por cima do stAlert; tem que ficar transparente */
[data-testid="stAlert"]{
  border-radius:3px!important;
  border-left:4px solid var(--ufc-red)!important;
  background:var(--surface)!important;
  color:var(--text)!important;
}
[data-testid="stAlert"] [data-testid="stAlertContainer"]{
  background:transparent!important;
  border:none!important;
}
[data-testid="stAlert"] *{color:var(--text)!important}
</style>
""", unsafe_allow_html=True)

# ──────────────────────────────────────────────
# HERO
# ──────────────────────────────────────────────
# 2ª palavra do título ganha destaque: contorno vazado no Fight Night,
# cor de acento nos demais.
_cls_b = "outline" if TEMA_ATUAL == "fightnight" else ""
_cls_t = "alt" if TEMA_ATUAL == "fightnight" else ""
_hero_html = f"""
<div class="nfx-hero">
  <span class="cs-bg">{T['ghost_c']}</span>
  <p class="nfx-brand">{T['brand']}</p>
  <h1 class="nfx-title {_cls_t}">
    {T['title_a']} <span class="{_cls_b}">{T['title_b']}</span>
    <span class="nfx-title-sub">{T['title_sub']}</span>
  </h1>
  <p class="nfx-subtitle">{T['subtitle']}</p>
  <span class="nfx-badge">{T['badge']}</span>
</div>
"""
if T.get("venue") or T.get("date"):
    _hero_html += f"""
<div class="event-info">
  <div class="venue">{T.get('venue','')}</div>
  <div class="date">{T.get('date','')}</div>
</div>
"""
if T.get("hero_art"):
    if T.get("hero_full"):
        # marcador pro CSS achar o iframe seguinte (components.html não aceita key)
        st.markdown('<div class="fn-hero-mark"></div>', unsafe_allow_html=True)
    _art, _art_h = T["hero_art"], T.get("hero_art_h", 470)
    if callable(_art):
        # hero montado dos dados do evento (fotos, cartéis); se falhar, o do cinturão
        try:
            _art, _art_h = _art(load_lutas(), _cfg_tema if isinstance(_cfg_tema, dict) else {}, T)
        except Exception:
            _art, _art_h = HERO_CINTURAO, 440
    components.html(_art, height=_art_h)
    if T.get("venue") or T.get("date"):
        st.markdown(f"""
<div class="event-info">
  <div class="venue">{T.get('venue','')}</div>
  <div class="date">{T.get('date','')}</div>
</div>
""", unsafe_allow_html=True)
else:
    st.markdown(_hero_html, unsafe_allow_html=True)







# ──────────────────────────────────────────────
# MOTOR DE PONTUAÇÃO (mesma lógica do original, adaptada pra Supabase)
# ──────────────────────────────────────────────
def calcular_ranking(palpites: pd.DataFrame, lutas: pd.DataFrame, resultados: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    if palpites.empty or lutas.empty or resultados.empty:
        return pd.DataFrame()

    res_map = resultados.set_index("luta_id")
    luta_map = lutas.set_index("id")
    lutas_ordenadas = sorted(lutas["id"].dropna().unique(), key=lambda x: int(x))

    f2_especial = bool(cfg.get("f2_especial", False))

    fotn_real = {str(cfg.get("fotn_1","")).strip().upper(),
                 str(cfg.get("fotn_2","")).strip().upper()} - {"", "NAN", "NONE"}
    potn_str = str(cfg.get("potn_1","")).strip().upper()
    potn_real = {p.strip() for p in potn_str.split(",")} - {""} if potn_str and potn_str != "NONE" else set()

    scores = {}
    for _, row in palpites.iterrows():
        nome = str(row["nome"]).strip()
        luta_id = int(row["luta_id"])
        palpite = str(row.get("palpite","")).strip()

        if nome not in scores:
            scores[nome] = {
                "Pontos":0, "Acertos":0, "Acerto_F1":0, "Acerto_F2":0,
                "_fotn_1":str(row.get("fotn_1","")).strip(),
                "_fotn_2":str(row.get("fotn_2","")).strip(),
                "_potn_1":str(row.get("potn_1","")).strip(),
                "_potn_2":str(row.get("potn_2","")).strip(),
                "Desempate_Lutas":{lid:0 for lid in lutas_ordenadas},
            }

        if luta_id not in res_map.index: continue
        vencedor = str(res_map.at[luta_id,"vencedor_real"]).strip().upper()
        if vencedor in ("EMPATE","CANCELADA","","SELECIONE","NONE"): continue

        tipo = str(luta_map.at[luta_id,"tipo"]).strip().upper() if luta_id in luta_map.index else "PRELIM"
        acertou = palpite.upper() == vencedor
        peso = 2 if tipo == "F1" else (2 if (tipo == "F2" and f2_especial) else 1)

        # peso custom da luta
        p_val = res_map.loc[luta_id,"pontos"] if "pontos" in res_map.columns else None
        if p_val is not None and str(p_val).strip() not in ("","nan","None"):
            try: peso = int(float(p_val))
            except: pass

        if acertou:
            scores[nome]["Pontos"] += peso
            scores[nome]["Acertos"] += 1
            if tipo == "F1": scores[nome]["Acerto_F1"] += 1
            if tipo == "F2": scores[nome]["Acerto_F2"] += 1
            scores[nome]["Desempate_Lutas"][luta_id] = 1

    # Bônus FOTN/POTN (Bonus separado pra coluna própria no ranking)
    for acc in scores.values():
        acc["Bonus"] = 0
        if fotn_real:
            fu = {acc["_fotn_1"].upper(), acc["_fotn_2"].upper()} - {"","NAN","NONE"}
            if fu and fu == fotn_real:
                acc["Pontos"] += 2
                acc["Bonus"] += 2
        if potn_real:
            pu = {acc["_potn_1"].upper(), acc["_potn_2"].upper()} - {"","NAN","NONE"}
            g = sum(1 for n in pu if n in potn_real)
            acc["Pontos"] += g
            acc["Bonus"] += g

    if not scores: return pd.DataFrame()

    linhas = []
    for n, v in scores.items():
        linha = {"Nome":n, "Pontos":v["Pontos"], "Acertos":v["Acertos"],
                 "Acerto_F1":v["Acerto_F1"], "Acerto_F2":v["Acerto_F2"],
                 "Bonus":v.get("Bonus", 0)}
        for lid in lutas_ordenadas:
            linha[f"Luta_{lid}"] = v["Desempate_Lutas"][lid]
        linhas.append(linha)

    df = pd.DataFrame(linhas)
    cols_sort = ["Pontos","Acertos"] + [f"Luta_{l}" for l in lutas_ordenadas] + ["Nome"]
    asc = [False,False] + [False]*len(lutas_ordenadas) + [True]
    df = df.sort_values(cols_sort, ascending=asc).reset_index(drop=True)
    df.insert(0, "Pos", range(1, len(df)+1))
    return df

# ──────────────────────────────────────────────
# IMAGEM DO RANKING PRO GRUPO (Pillow, já vem com o Streamlit)
# Desenha em 2x e reduz pra 1080px; fontes do Google Fonts baixadas uma vez.
# ──────────────────────────────────────────────
import io, os, urllib.request

_FONTES_URL = {
    "anton": "ofl/anton/Anton-Regular.ttf",
    "cond_sb": "ofl/barlowcondensed/BarlowCondensed-SemiBold.ttf",
    "cond_b": "ofl/barlowcondensed/BarlowCondensed-Bold.ttf",
    "cond_m": "ofl/barlowcondensed/BarlowCondensed-Medium.ttf",
    "barlow_sb": "ofl/barlow/Barlow-SemiBold.ttf",
}

@st.cache_resource(show_spinner=False)
def _baixar_fontes(pasta="/tmp/uvr_fontes"):
    """Baixa as fontes do Google Fonts uma vez; sem rede, devolve o que tiver."""
    os.makedirs(pasta, exist_ok=True)
    out = {}
    for k, rel in _FONTES_URL.items():
        p = os.path.join(pasta, os.path.basename(rel))
        if not os.path.exists(p):
            try:
                req = urllib.request.Request(
                    "https://raw.githubusercontent.com/google/fonts/main/" + rel,
                    headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = r.read()
                with open(p, "wb") as f:
                    f.write(data)
            except Exception:
                continue
        out[k] = p
    return out

ESTILOS_IMG = {
    # evento numerado: página de ouro fosco, o preto marca o campeão
    "dourado": {
        "bg_top": (214, 178, 92), "bg_bot": (150, 113, 38), "glow": (255, 238, 186, 120),
        "txt": (30, 22, 6), "txt2": (74, 56, 20), "linha": (40, 28, 6, 120),
        "acento": (30, 22, 6),
        "camp_a": (30, 26, 18), "camp_b": (8, 7, 5), "camp_txt": (246, 231, 184),
        "camp_nome": (244, 212, 92), "camp_borda": (232, 199, 102),
        "card_a": (255, 240, 196, 92), "card_b": (255, 236, 180, 38), "card_borda": (60, 42, 8, 70),
        "card_txt": (34, 25, 8), "card_txt2": (92, 70, 26),
        "ava": (23, 20, 15), "ava_txt": (246, 231, 184),
        "linha_a": (255, 238, 190, 70), "linha_b": (255, 236, 180, 26), "linha_borda": (60, 42, 8, 55),
        "pos_txt": (92, 66, 14), "pts_txt": (30, 22, 6),
        "pill": (8, 7, 5), "pill_txt": (244, 212, 92),
        "num_pod": {2: (96, 98, 108), 3: (128, 72, 30)},
        "grao": 7,
    },
    # Fight Night: preto com brasa vermelha, o ouro marca o campeão
    "preto": {
        "bg_top": (14, 14, 17), "bg_bot": (5, 5, 6), "glow": (190, 8, 8, 60),
        "txt": (255, 255, 255), "txt2": (150, 150, 158), "linha": (255, 255, 255, 40),
        "acento": (210, 10, 10),
        "camp_a": (244, 214, 128), "camp_b": (176, 136, 44), "camp_txt": (26, 19, 4),
        "camp_nome": (16, 12, 3), "camp_borda": (255, 232, 160),
        "card_a": (30, 30, 34, 255), "card_b": (17, 17, 20, 255), "card_borda": (255, 255, 255, 28),
        "card_txt": (255, 255, 255), "card_txt2": (150, 150, 158),
        "ava": (10, 10, 12), "ava_txt": (255, 255, 255),
        "linha_a": (24, 24, 28, 255), "linha_b": (15, 15, 18, 255), "linha_borda": (255, 255, 255, 22),
        "pos_txt": (210, 10, 10), "pts_txt": (232, 199, 102),
        "pill": (16, 12, 3), "pill_txt": (244, 214, 128),
        "num_pod": {2: (200, 202, 210), 3: (214, 140, 86)},
        "grao": 5,
    },
}
_ANEL = {1: ((255, 226, 130), (176, 128, 30)), 2: ((236, 236, 240), (150, 152, 160)),
         3: ((232, 160, 104), (140, 82, 40))}

def gerar_imagem_ranking(linhas, estilo="dourado", titulo="RANKING FINAL",
                         evento="", detalhe="", fontes=None, rotulo="CAMPEÃO DA NOITE") -> bytes:
    """linhas: [{"pos","nome","pts","acertos","bonus"}] já ordenadas. PNG 1080px de largura."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageChops
    import numpy as np

    E = ESTILOS_IMG.get(estilo, ESTILOS_IMG["dourado"])
    fontes = fontes or {}
    S = 2                      # desenha em 2x e reduz: bordas lisas
    W = 1080
    P = 64                     # margem

    def F(k, tam):
        try:
            return ImageFont.truetype(fontes[k], int(tam * S))
        except Exception:
            try:
                return ImageFont.load_default(int(tam * S))
            except Exception:
                return ImageFont.load_default()

    n = len(linhas)
    resto = max(0, n - 3)
    LH = 84                                         # altura de cada linha (4º em diante)
    y_camp, h_camp = 346, 452
    y_pod, h_pod = y_camp + h_camp + 28, 214
    y_lin = (y_pod + h_pod + 36) if n > 1 else (y_camp + h_camp + 36)
    H = y_lin + resto * LH + (150 if resto else 120)
    if n <= 1:
        H = y_camp + h_camp + 150

    s = lambda v: int(round(v * S))
    img = Image.new("RGBA", (s(W), s(H)), E["bg_bot"] + (255,))

    # fundo: degradê vertical + brilho no topo + grão
    grad = Image.linear_gradient("L").resize((s(W), s(H)))
    topo = Image.new("RGBA", img.size, E["bg_top"] + (255,))
    img = Image.composite(img, topo, grad)
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([s(-200), s(-520), s(W + 200), s(520)], fill=E["glow"])
    glow = glow.filter(ImageFilter.GaussianBlur(s(140)))
    img = Image.alpha_composite(img, glow)
    rng = np.random.default_rng(7)
    arr = np.asarray(img).astype(np.int16)
    ruido = rng.integers(-E["grao"], E["grao"] + 1, size=arr.shape[:2])[..., None]
    arr[..., :3] = np.clip(arr[..., :3] + ruido, 0, 255)
    img = Image.fromarray(arr.astype(np.uint8), "RGBA")

    d = ImageDraw.Draw(img)

    def larg(txt, fonte, esp=0):
        if not txt:
            return 0
        return d.textlength(txt, font=fonte) + esp * S * (len(txt) - 1)

    def texto(x, y, txt, fonte, cor, esp=0, ancora="l"):
        """Texto com espaçamento entre letras; ancora l/c/r em x, y = topo da caixa."""
        w = larg(txt, fonte, esp)
        x = s(x) - (w / 2 if ancora == "c" else w if ancora == "r" else 0)
        if not esp:
            d.text((x, s(y)), txt, font=fonte, fill=cor)
            return
        for ch in txt:
            d.text((x, s(y)), ch, font=fonte, fill=cor)
            x += d.textlength(ch, font=fonte) + esp * S

    def caber(txt, k, tam, max_w, minimo=20, esp=0):
        while tam > minimo and larg(txt, F(k, tam), esp) > s(max_w):
            tam -= 2
        return F(k, tam)

    def sombra(box, raio, forca=110, blur=26, dy=14):
        nonlocal img, d
        cam = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(cam).rounded_rectangle(
            [s(box[0]), s(box[1] + dy), s(box[2]), s(box[3] + dy)], s(raio), fill=(0, 0, 0, forca))
        img = Image.alpha_composite(img, cam.filter(ImageFilter.GaussianBlur(s(blur))))
        d = ImageDraw.Draw(img)

    def placa(box, raio, c1, c2, borda=None, larg_borda=2):
        """Retângulo arredondado com degradê vertical (cores RGB ou RGBA)."""
        nonlocal img, d
        x0, y0, x1, y1 = [s(v) for v in box]
        w, h = x1 - x0, y1 - y0
        c1 = c1 if len(c1) == 4 else c1 + (255,)
        c2 = c2 if len(c2) == 4 else c2 + (255,)
        g = Image.linear_gradient("L").resize((w, h))
        a = Image.new("RGBA", (w, h), c1)
        b = Image.new("RGBA", (w, h), c2)
        cor = Image.composite(b, a, g)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], s(raio), fill=255)
        alfa = ImageChops.multiply(cor.getchannel("A"), mask)
        cor.putalpha(alfa)
        cam = Image.new("RGBA", img.size, (0, 0, 0, 0))
        cam.paste(cor, (x0, y0))
        img = Image.alpha_composite(img, cam)
        d = ImageDraw.Draw(img)
        if borda:
            cam = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(cam).rounded_rectangle([x0, y0, x1 - 1, y1 - 1], s(raio),
                                                  outline=borda, width=s(larg_borda))
            img = Image.alpha_composite(img, cam)
            d = ImageDraw.Draw(img)

    def iniciais(nome):
        p = [x for x in str(nome).split() if x]
        if not p:
            return "?"
        return (p[0][0] + p[-1][0]).upper() if len(p) > 1 else p[0][:2].upper()

    def avatar(cx, cy, r, nome, pos, anel=7):
        nonlocal img, d
        a1, a2 = _ANEL.get(pos, ((90, 90, 96), (50, 50, 56)))
        placa((cx - r - anel, cy - r - anel, cx + r + anel, cy + r + anel), r + anel, a1, a2)
        d.ellipse([s(cx - r), s(cy - r), s(cx + r), s(cy + r)], fill=E["ava"])
        f = F("anton", r * 0.78)
        t = iniciais(nome)
        bb = d.textbbox((0, 0), t, font=f)
        d.text((s(cx) - (bb[0] + bb[2]) / 2, s(cy) - (bb[1] + bb[3]) / 2), t, font=f, fill=E["ava_txt"])

    def coroa(cx, cy, w, cor1, cor2):
        nonlocal img, d
        h = w * 0.62
        x0, y0 = cx - w / 2, cy - h / 2
        pts = [(x0, y0 + h), (x0, y0 + h * 0.28), (x0 + w * 0.27, y0 + h * 0.62),
               (cx, y0), (x0 + w * 0.73, y0 + h * 0.62), (x0 + w, y0 + h * 0.28), (x0 + w, y0 + h)]
        mask = Image.new("L", img.size, 0)
        md = ImageDraw.Draw(mask)
        md.polygon([(s(x), s(y)) for x, y in pts], fill=255)
        for px, py in ((x0, y0 + h * 0.28), (cx, y0), (x0 + w, y0 + h * 0.28)):
            md.ellipse([s(px - w * .075), s(py - w * .075), s(px + w * .075), s(py + w * .075)], fill=255)
        g = Image.linear_gradient("L").resize(img.size)
        cor = Image.composite(Image.new("RGBA", img.size, cor2 + (255,)),
                              Image.new("RGBA", img.size, cor1 + (255,)), g)
        img = Image.composite(cor, img, mask)
        d = ImageDraw.Draw(img)
        d.rectangle([s(x0), s(y0 + h * 0.86), s(x0 + w), s(y0 + h)], fill=cor2)

    def posicao(x, y_meio, num, tam, cor, ancora="l"):
        """'4º' com o º pequeno e alto; y_meio = centro vertical do número."""
        fn, fo = F("anton", tam), F("cond_b", tam * 0.46)
        t = str(num)
        bb = d.textbbox((0, 0), t, font=fn)
        wn = bb[2] - bb[0]
        bo = d.textbbox((0, 0), "º", font=fo)
        wo = bo[2] - bo[0]
        total = wn + s(3) + wo
        x0 = s(x) - (total / 2 if ancora == "c" else total if ancora == "r" else 0)
        ytop = s(y_meio) - (bb[1] + bb[3]) / 2
        d.text((x0 - bb[0], ytop), t, font=fn, fill=cor)
        d.text((x0 + wn + s(3) - bo[0], ytop + bb[1] - bo[1]), "º", font=fo, fill=cor)

    def filete(y, x0, x1, cor, losango=True):
        d.line([s(x0), s(y), s(x1), s(y)], fill=cor, width=s(2))
        if losango:
            cx = (x0 + x1) / 2
            d.polygon([(s(cx), s(y - 9)), (s(cx + 9), s(y)), (s(cx), s(y + 9)), (s(cx - 9), s(y))],
                      fill=E["acento"])

    # ── cabeçalho ──
    f_marca = F("cond_sb", 26)
    marca = "BOLÃO UVR"
    wm = larg(marca, f_marca, 9) / S
    texto(W / 2, 62, marca, f_marca, E["txt2"], esp=9, ancora="c")
    d.line([s(W / 2 - wm / 2 - 120), s(79), s(W / 2 - wm / 2 - 24), s(79)], fill=E["linha"], width=s(2))
    d.line([s(W / 2 + wm / 2 + 24), s(79), s(W / 2 + wm / 2 + 120), s(79)], fill=E["linha"], width=s(2))
    f_tit = caber(titulo.upper(), "anton", 120, W - 2 * P, esp=2)
    texto(W / 2, 96, titulo.upper(), f_tit, E["txt"], esp=2, ancora="c")
    if evento:
        f_ev = caber(evento.upper(), "cond_b", 36, W - 2 * P, esp=5)
        texto(W / 2, 262, evento.upper(), f_ev, E["acento"] if estilo == "preto" else E["txt"], esp=5, ancora="c")

    if not linhas:
        out = img.resize((W, H), Image.LANCZOS).convert("RGB")
        b = io.BytesIO(); out.save(b, "PNG", optimize=True); return b.getvalue()

    # ── campeão ──
    c = linhas[0]
    bx = (P, y_camp, W - P, y_camp + h_camp)
    sombra(bx, 28, forca=150 if estilo == "dourado" else 200)
    placa(bx, 28, E["camp_a"], E["camp_b"], borda=E["camp_borda"] + (200,), larg_borda=3)
    # filetes internos
    d.rounded_rectangle([s(P + 12), s(y_camp + 12), s(W - P - 12), s(y_camp + h_camp - 12)], s(20),
                        outline=E["camp_borda"] + (70,), width=s(1))
    cor_c1, cor_c2 = ((255, 226, 130), (196, 146, 40)) if estilo == "dourado" else ((40, 30, 8), (12, 9, 2))
    coroa(W / 2, y_camp + 62, 78, cor_c1, cor_c2)
    avatar(W / 2, y_camp + 178, 68, c["nome"], 1, anel=8)
    lab = rotulo
    ac_txt = lambda n: f"{n} ACERTO" if n == 1 else f"{n} ACERTOS"
    f_lab = F("cond_sb", 24)
    texto(W / 2, y_camp + 268, lab, f_lab, E["camp_txt"], esp=7, ancora="c")
    f_nome = caber(str(c["nome"]).upper(), "anton", 66, W - 2 * P - 80, esp=1)
    texto(W / 2, y_camp + 298, str(c["nome"]).upper(), f_nome, E["camp_nome"], esp=1, ancora="c")
    stats = f'{c["pts"]} PTS   ·   {ac_txt(c["acertos"])}' + (f'   ·   +{c["bonus"]} BÔNUS' if c.get("bonus") else "")
    f_st = F("cond_sb", 27)
    texto(W / 2, y_camp + 396, stats, f_st, E["camp_txt"], esp=3, ancora="c")

    # ── 2º e 3º ──
    if n > 1:
        gap = 24
        cw = (W - 2 * P - gap) / 2
        for i, r in enumerate(linhas[1:3]):
            x0 = P + i * (cw + gap)
            box = (x0, y_pod, x0 + cw, y_pod + h_pod)
            sombra(box, 22, forca=70 if estilo == "dourado" else 160, blur=18, dy=10)
            placa(box, 22, E["card_a"], E["card_b"], borda=E["card_borda"], larg_borda=2)
            avatar(x0 + 78, y_pod + h_pod / 2 - 10, 46, r["nome"], r["pos"], anel=6)
            # número grande da posição
            cor_num = E["num_pod"].get(r["pos"], E["card_txt2"])
            posicao(x0 + cw - 28, y_pod + 58, r["pos"], 62, cor_num, ancora="r")
            tx = x0 + 148
            f_n = caber(str(r["nome"]).upper(), "anton", 36, cw - 148 - 24)
            texto(tx, y_pod + 104, str(r["nome"]).upper(), f_n, E["card_txt"])
            texto(tx, y_pod + 152, f'{r["pts"]} PTS · {ac_txt(r["acertos"])}', F("cond_sb", 24), E["card_txt2"], esp=2)

    # ── demais ──
    for k, r in enumerate(linhas[3:]):
        y0 = y_lin + k * LH
        box = (P, y0, W - P, y0 + LH - 12)
        placa(box, 16, E["linha_a"], E["linha_b"], borda=E["linha_borda"], larg_borda=2)
        cy = y0 + (LH - 12) / 2
        posicao(P + 66, cy, r["pos"], 38, E["pos_txt"], ancora="c")
        f_n = caber(str(r["nome"]), "barlow_sb", 32, W - 2 * P - 400)
        bb = d.textbbox((0, 0), str(r["nome"]), font=f_n)
        d.text((s(P + 124), s(cy) - (bb[1] + bb[3]) / 2), str(r["nome"]), font=f_n, fill=E["card_txt"])
        # pontos à direita + acertos
        f_p = F("anton", 40)
        pt = str(r["pts"])
        bb = d.textbbox((0, 0), pt, font=f_p)
        xr = s(W - P - 92)
        d.text((xr - bb[2], s(cy) - (bb[1] + bb[3]) / 2), pt, font=f_p, fill=E["pts_txt"])
        f_u = F("cond_sb", 22)
        bb2 = d.textbbox((0, 0), "PTS", font=f_u)
        d.text((xr + s(10), s(cy) - (bb2[1] + bb2[3]) / 2 + s(2)), "PTS", font=f_u, fill=E["card_txt2"])
        ac = ac_txt(r["acertos"]).lower()
        f_a = F("cond_m", 24)
        bb3 = d.textbbox((0, 0), ac, font=f_a)
        d.text((xr - bb[2] - s(28) - bb3[2], s(cy) - (bb3[1] + bb3[3]) / 2), ac, font=f_a, fill=E["card_txt2"])

    # ── rodapé ──
    yf = H - 104
    filete(yf, P + 120, W - P - 120, E["linha"])
    if detalhe:
        texto(W / 2, yf + 28, detalhe.upper(), F("cond_sb", 24), E["txt2"], esp=5, ancora="c")
    texto(W / 2, yf + 62, "QUEM CRAVAR MAIS LEVA A NOITE", F("cond_m", 20), E["txt2"], esp=6, ancora="c")

    out = img.resize((W, H), Image.LANCZOS).convert("RGB")
    b = io.BytesIO()
    out.save(b, "JPEG", quality=93, subsampling=0, optimize=True)
    return b.getvalue()

def botao_whatsapp(img_bytes: bytes, nome_arq: str, legenda: str = ""):
    """Botão que abre o 'compartilhar' do celular já com a imagem (Web Share API).
    O iframe do components.html não tem permissão de web-share, então o share é
    chamado na janela do app (window.parent, mesma origem); o toque no iframe vale
    como gesto do usuário pra ela também. Sem suporte (computador): baixa a imagem
    e abre o WhatsApp com a legenda."""
    import base64, json as _json
    b64 = base64.b64encode(img_bytes).decode()
    components.html(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Oswald:wght@600&display=swap');
html,body{{margin:0;background:transparent}}
#wa{{width:100%;height:52px;border:0;border-radius:6px;cursor:pointer;
  background:linear-gradient(180deg,#25D366,#1DA851);color:#fff;
  font-family:'Oswald',sans-serif;font-weight:600;font-size:16px;letter-spacing:.14em;
  box-shadow:0 6px 18px -6px rgba(29,168,81,.6)}}
#wa:active{{transform:translateY(1px)}}
#msg{{font:12px/1.3 sans-serif;color:#888;margin-top:6px;text-align:center}}
</style>
<button id="wa">📲 ENVIAR NO WHATSAPP</button><div id="msg"></div>
<script>
const B64 = "{b64}", NOME = {_json.dumps(nome_arq)}, TXT = {_json.dumps(legenda)};
const P = (function(){{ try {{ return window.parent.navigator ? window.parent : window; }} catch(e) {{ return window; }} }})();
function bytes(){{ const s = atob(B64), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u; }}
function planoB(){{
  const blob = new P.Blob([bytes()], {{type:"image/jpeg"}});
  const a = P.document.createElement("a");
  a.href = P.URL.createObjectURL(blob); a.download = NOME;
  P.document.body.appendChild(a); a.click(); a.remove();
  P.open("https://wa.me/?text=" + encodeURIComponent(TXT), "_blank");
  document.getElementById("msg").textContent = "Imagem baixada. Anexe no WhatsApp que abriu.";
}}
document.getElementById("wa").addEventListener("click", async () => {{
  try {{
    const f = new P.File([bytes()], NOME, {{type:"image/jpeg"}});
    const nav = P.navigator;
    if (nav.share && nav.canShare && nav.canShare({{files:[f]}})) {{
      await nav.share({{files:[f], text:TXT}});
    }} else {{ planoB(); }}
  }} catch (e) {{
    if (e && e.name === "AbortError") return;   // a pessoa fechou o compartilhar
    planoB();
  }}
}});
</script>""", height=82)


# ──────────────────────────────────────────────
# CRONÔMETRO
# ──────────────────────────────────────────────
def render_timer(target_str: str, title: str, color=None, end_text="ENCERRADO"):
    color = color or T["accent"]
    try:
        dt_obj = datetime.strptime(target_str, "%d/%m/%Y %H:%M")
        iso_str = dt_obj.strftime("%Y-%m-%dT%H:%M:00-03:00")
        html = f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Oswald:wght@500&display=swap');
        .tbox{{background:{T["surface"]};border:1px solid {color};border-radius:4px;padding:14px;text-align:center;margin-bottom:18px;position:relative;overflow:hidden;box-shadow:0 0 20px {color}33}}
        .tbox::before{{content:"";position:absolute;inset:0;background:linear-gradient(90deg,transparent,{color}30,transparent);animation:sweep 3s infinite}}
        @keyframes sweep{{0%{{transform:translateX(-100%)}}100%{{transform:translateX(100%)}}}}
        .ttitle{{font-family:'Oswald',sans-serif;color:{T['muted']};font-size:.85rem;letter-spacing:.22em;text-transform:uppercase;position:relative;font-weight:600}}
        .ttime{{font-family:'Bebas Neue',sans-serif;font-size:2.6rem;color:{color};letter-spacing:.05em;margin-top:-2px;position:relative;text-shadow:0 0 25px {color}80}}
        </style>
        <div class="tbox">
          <div class="ttitle">{title}</div>
          <div class="ttime" id="clk">CALCULANDO...</div>
        </div>
        <script>
        var t=new Date("{iso_str}").getTime();
        var x=setInterval(function(){{
          var n=new Date().getTime(); var d=t-n;
          if(d<0){{clearInterval(x); document.getElementById("clk").innerHTML="{end_text}"; return}}
          var dd=Math.floor(d/(1000*60*60*24));
          var hh=Math.floor((d%(1000*60*60*24))/(1000*60*60));
          var mm=Math.floor((d%(1000*60*60))/(1000*60));
          var ss=Math.floor((d%(1000*60))/1000);
          var s=""; if(dd>0) s+=dd+"d ";
          s+=(hh<10?"0":"")+hh+"h "+(mm<10?"0":"")+mm+"m "+(ss<10?"0":"")+ss+"s";
          document.getElementById("clk").innerHTML=s;
        }},1000);
        </script>
        """
        components.html(html, height=120)
    except Exception:
        pass

# ──────────────────────────────────────────────
# TABS
# ──────────────────────────────────────────────
tab_votar, tab_ranking, tab_admin = st.tabs(["🥊 Palpitar", "🏆 Ranking", "🔐 Admin"])

# ============== VOTAR ==============
PICK_JS = """<script>
(function () {
  var w = window.parent, d = w.document;
  if (w.__pkRapido) return;
  w.__pkRapido = true;
  d.addEventListener("click", function (e) {
    var card = e.target.closest && e.target.closest('[class*="st-key-pk"]');
    if (!card || !card.querySelector("button")) return;
    var m = card.className.match(/st-key-pk(\\d+)([ab])/);
    if (!m) return;
    var outro = d.querySelector(".st-key-pk" + m[1] + (m[2] === "a" ? "b" : "a"));
    card.setAttribute("data-pk", "on");
    if (outro) outro.setAttribute("data-pk", "off");
  }, true);
})();
</script>"""

def status_bolao(cfg):
    """ABERTO / AGUARDANDO / FECHADO pelo bloqueio e pelos horários (BRT)."""
    agora = datetime.utcnow() - timedelta(hours=3)
    status = "ABERTO"
    abertura_str = (cfg.get("abertura") or "").strip()
    fechamento_str = (cfg.get("fechamento") or "").strip()

    if cfg.get("bloqueado"): status = "FECHADO"
    if abertura_str:
        try:
            if agora < datetime.strptime(abertura_str, "%d/%m/%Y %H:%M"):
                status = "AGUARDANDO"
        except: pass
    if fechamento_str and status != "AGUARDANDO":
        try:
            if agora >= datetime.strptime(fechamento_str, "%d/%m/%Y %H:%M"):
                status = "FECHADO"
        except: pass
    return status

with tab_votar:
    lutas = load_lutas()
    cfg = load_config()
    status = status_bolao(cfg)
    abertura_str = (cfg.get("abertura") or "").strip()
    fechamento_str = (cfg.get("fechamento") or "").strip()

    if lutas.empty:
        st.warning("Nenhuma luta cadastrada ainda.")
    elif status == "AGUARDANDO":
        st.info(f"⏳ Os palpites abrem em **{abertura_str}** (BRT).")
        render_timer(abertura_str, "ABRE EM", color="#46d369", end_text="ABERTO · ATUALIZE")
    elif status == "FECHADO":
        st.error("🚨 BOLÃO ENCERRADO · O evento já começou.")
        st.info("Acompanhe na aba Ranking. Boa sorte!")
    else:
        if fechamento_str:
            render_timer(fechamento_str, "FECHA EM", color=T["accent"], end_text="FECHADO!")

        # A tela de palpites roda isolada (st.fragment): cada toque num lutador
        # refaz só ela, não o hero, o ranking e o admin. A seleção ainda aparece
        # na hora do toque, antes do servidor responder (ver PICK_JS).
        @st.fragment
        def _tela_palpites():
            st.markdown('<div class="section-title">Identifique-se</div>', unsafe_allow_html=True)
            nome_usuario = st.text_input("Nome", placeholder="Seu nome completo", label_visibility="collapsed")

            st.markdown('<div class="section-title">Palpites</div>', unsafe_allow_html=True)
            palpites_usuario = {}
            todos_lutadores = []
            confrontos = []  # (id, lutador_1, lutador_2) na ordem do card

            tag_map = {
                "F1": ("main", "LUTA PRINCIPAL"),
                "F2": ("co-main", "CO-MAIN"),
                "PRINCIPAL": ("", "CARD PRINCIPAL"),
                "PRELIM": ("prelim", "PRELIMINAR"),
            }

            # ── Fotos dos lutadores ──
            # UFC: headshots oficiais (só quem já tem contrato)
            # ESPN: https://a.espncdn.com/combiner/i?img=/i/headshots/mma/players/full/{ID}.png&h=200&w=200&scale=crop
            #   → pega o ID na URL do perfil: espn.com/mma/fighter/_/id/{ID}/nome
            _ESPN = "https://a.espncdn.com/combiner/i?img=/i/headshots/mma/players/full/{}.png&h=200&w=200&scale=crop"
            FOTOS = {
                # UFC Sacramento
                "ANTHONY HERNANDEZ": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/HERNANDEZ_ANTHONY_08-22.png",
                "GREGORY RODRIGUES": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/RODRIGUES_GREGORY_08-22.png",
                "SERGHEI SPIVAC": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/SPIVAC_SERGHEI_08-22.png",
                "VITOR PETRINO": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/PETRINO_VITOR_08-22.png",
                "REINIER DE RIDDER": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/DE-RIDDER_REINIER_08-22.png",
                "ROMAN DOLIDZE": "https://ufc.com/images/styles/event_results_athlete_headshot/s3/2026-08/DOLIDZE_ROMAN_08-22.png",
                # DWCS S10 W3 (ESPN)
                "BELLA MIR":          _ESPN.format(5369428),
                "ALEX APODACA":       _ESPN.format(5394582),
                "MARIO PIAZZON":      _ESPN.format(5149190),
                "GUILHERME URIEL":    _ESPN.format(5220468),
                "GARY BALLETTO":      _ESPN.format(4351084),
                "SEAN CLANCY JR.":    _ESPN.format(5364353),
                "RONALD HUMPHREY":    _ESPN.format(5361909),
                "ALEXIS MIRANDA":     _ESPN.format(5364354),
                "CARLOS PETRUZZELLA": _ESPN.format(5264647),
                "NICK GALANTI":       _ESPN.format(5296770),
            }

            def iniciais(nome):
                partes = [p for p in nome.split() if p]
                if len(partes) >= 2:
                    return (partes[0][0] + partes[-1][0]).upper()
                return nome[:2].upper()

            def avatar_html(nome, lado, url_direta=None):
                url = (url_direta or "").strip() or FOTOS.get(nome.strip().upper())
                ini = iniciais(nome)
                borda = T["accent"] if lado == "l" else T["accent_bright"]
                if url:
                    from urllib.parse import quote
                    proxy = "https://images.weserv.nl/?url=" + quote(url.replace("https://", ""), safe="") + "&w=200"
                    fb = "this.parentElement.innerHTML='<span class=&quot;ini&quot;>" + ini + "</span>'"
                    return (
                        f'<div class="av" style="border-color:{borda}">'
                        f'<img src="{url}" alt="{nome}" '
                        f'onerror="if(!this.dataset.p){{this.dataset.p=1;this.src=\'{proxy}\';}}else{{{fb}}}">'
                        f'</div>'
                    )
                return f'<div class="av" style="border-color:{borda}"><span class="ini">{ini}</span></div>'

            _c = T["accent"]; _cb = T["accent_bright"]; _sf = T["surface"]; _sf2 = T["surface_2"]
            _bd = T["border"]; _mu = T["muted"]
            CARD_CSS = f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Anton&family=Oswald:wght@400;700&display=swap');
        *{{box-sizing:border-box;margin:0;padding:0}}
        body{{background:transparent;font-family:'Oswald',sans-serif}}
        .fc{{
          background:linear-gradient(135deg,{_sf} 0%,{_sf2} 100%);
          border:1px solid {_bd};
          border-left:4px solid {_c};
          border-radius:4px;
          padding:.9rem 1.1rem;
          position:relative;
        }}
        .fc.main{{
          border:1px solid {_c};
          border-left:5px solid {_c};
          background:linear-gradient(135deg,{_sf} 0%,{_sf2} 100%);
          box-shadow:0 0 25px {_c}38;
        }}
        .fc.co-main{{
          border-left-color:{_cb};
          background:linear-gradient(135deg,{_sf} 0%,{_sf2} 100%);
          border-color:{_bd};
        }}
        .tag{{
          display:inline-block;font-size:.62rem;font-weight:700;letter-spacing:.22em;
          padding:3px 10px;background:{_c};color:#000;text-transform:uppercase;
          margin-bottom:.6rem;
        }}
        .tag.main{{background:{_c};color:#000;font-weight:700}}
        .tag.co-main{{background:transparent;color:{_cb};border:1px solid {_c};font-weight:700}}
        .tag.prelim{{background:transparent;color:{_mu};border:1px solid {_bd}}}
        .row{{display:flex;align-items:center;justify-content:space-between;gap:8px}}
        .blk{{display:flex;flex-direction:column;align-items:center;flex:1;min-width:0}}
        .av{{
          width:74px;height:74px;border-radius:50%;overflow:hidden;
          border:3px solid {_c};background:#141414;
          display:flex;align-items:center;justify-content:center;flex-shrink:0;
        }}
        .fc.main .av{{width:84px;height:84px}}
        .av img{{width:100%;height:100%;object-fit:cover;object-position:center top;display:block}}
        .ini{{font-family:'Anton',sans-serif;font-size:1.5rem;color:{_mu}}}
        .nm{{
          font-family:'Anton',sans-serif;font-size:.9rem;letter-spacing:.02em;color:#fff;
          text-transform:uppercase;margin-top:.5rem;text-align:center;line-height:1.15;
        }}
        .fc.main .nm{{font-size:1rem}}
        .mid{{flex-shrink:0;padding:0 4px;margin-bottom:1.6rem}}
        .mid span{{font-family:'Anton',sans-serif;font-size:1rem;color:{_cb};letter-spacing:.06em}}
        .fc.main .mid span,.fc.co-main .mid span{{color:{_c}}}
        </style>
        """

            # ── Escolha clicável: a foto E o nome formam um único botão ────────
            # st.markdown remove <img>, mas NAO remove background-image dentro de
            # <style>. Entao a foto entra como fundo de um st.button de verdade,
            # que vive no documento principal (nao num iframe) e devolve o clique.
            # O gancho e a classe st-key-<key>, gerada pelo Streamlit >= 1.39.
            from urllib.parse import quote as _q

            def _camadas_foto(nome, url):
                """Fundo do avatar: foto -> proxy weserv -> cor chapada."""
                u = (url or "").strip() or FOTOS.get(nome.strip().upper(), "")
                if not u:
                    return None
                prox = "https://images.weserv.nl/?url=" + _q(u.replace("https://", ""), safe="") + "&w=220"
                return (f"url('{u}') center/cover no-repeat, "
                        f"url('{prox}') center/cover no-repeat, #171A20")

            # cores dos cards de escolha (palpite e bônus); o tema pode trocar via "pick"
            PK = {
                "borda": "var(--border)", "borda_sel": "var(--ufc-red-bright)",
                "foto_bd": "#39414D", "foto_bd_sel": "var(--ufc-red-bright)",
                "txt": "#C8CDD6", "txt_sel": "#fff",
                "fundo": "linear-gradient(180deg,rgba(30,36,48,.26),rgba(12,15,20,.16))",
                "fundo_sel": "linear-gradient(180deg,var(--sel-a),var(--sel-b))",
                "glow_sel": "0 0 0 1px var(--ufc-red-bright),0 10px 30px var(--sel-glow)",
                "chk": "var(--ufc-red-bright)", "chk_txt": "#fff",
                "rec": "var(--muted)", "rec_sel": "#E6E9EE", "hover": "var(--ufc-red-bright)",
                "foto_vazia": "#171A20", "ini": "var(--muted)", "bx_txt": "#fff",
                "idade": "#E5484D", "idade_sel": "#FF6369",
            }
            PK.update(T.get("pick", {}))

            def _cores_pick(px, sel, band, rec, idade, oposto=False):
                """Só o que muda entre escolhido e não escolhido, sob o seletor px.
                Sai duas vezes por card: o estado real (px = .st-key-X) e o oposto sob
                [data-pk], que o toque marca na hora, antes do servidor responder."""
                b = f'{px} div[data-testid="stButton"]>button'
                _mc = f'{b} div[data-testid="stMarkdownContainer"]'
                # bandeira: camada de fundo no topo-esquerdo, antes do gradiente
                _bandeira = f"url('{band}') 11px 11px/26px auto no-repeat," if band else ""
                fundo = PK["fundo_sel"] if sel else PK["fundo"]
                # não escolhido não tem sombra própria; só o "oposto" precisa apagar o brilho
                glow = (f"box-shadow:{PK['glow_sel']}!important;" if sel
                        else "box-shadow:none!important;" if oposto else "")
                css = f'''
{b}{{background:{_bandeira}{fundo}!important;border:2px solid {PK["borda_sel"] if sel else PK["borda"]}!important;
 {glow}color:{PK["txt_sel"] if sel else PK["txt"]}!important}}
{b}::before{{border-color:{PK["foto_bd_sel"] if sel else PK["foto_bd"]}!important}}'''
                if sel:
                    css += f'''
{b}::after{{content:"\\2713";position:absolute;top:9px;right:9px;
 width:21px;height:21px;border-radius:50%;background:{PK["chk"]};
 color:{PK["chk_txt"]};font-size:12px;line-height:21px;text-align:center;font-weight:700}}'''
                else:
                    css += f"\n{b}::after{{content:none}}"
                if rec or idade:
                    css += f'''
{_mc}::before{{color:{PK["rec_sel"] if sel else PK["rec"]}}}
{_mc}::after{{color:{PK["idade_sel"] if sel else PK["idade"]}}}'''
                return css

            # Regras iguais em todos os cards saem uma vez só (PICK_CSS); por card
            # vai só o que muda (altura, foto, cartel/idade e cores). Cada toque
            # reenvia esse CSS pro celular, então quanto menor, mais rápido.
            _P = '[class*="st-key-pk"] div[data-testid="stButton"]>button'
            _PM = f'{_P} div[data-testid="stMarkdownContainer"]'
            PICK_CSS = f'''
{_P}{{position:relative;width:100%;margin:0;padding:92px 8px 14px!important;
 border-radius:16px!important;clip-path:none!important;font-family:inherit!important;font-weight:700!important;
 font-size:.82rem!important;letter-spacing:.03em!important;line-height:1.15!important;
 white-space:normal!important;transition:border-color .15s,box-shadow .15s,transform .12s,background .12s}}
{_P}:hover{{border-color:{PK["hover"]}!important;transform:translateY(-2px)}}
{_P}:focus{{box-shadow:0 0 0 2px {PK["hover"]}!important}}
{_PM}{{position:absolute!important;left:6px;right:6px;bottom:10px;margin:0!important;z-index:2;text-align:center;
 display:flex;flex-wrap:wrap;justify-content:center;align-items:baseline;column-gap:5px}}
{_P} p{{position:static!important;margin:0!important;line-height:1.14!important;text-align:center;
 white-space:normal!important;overflow-wrap:anywhere;word-break:break-word;flex:0 0 100%}}
{_P}::before{{position:absolute;top:14px;left:50%;transform:translateX(-50%);
 width:72px;height:72px;border-radius:50%;border:2px solid;
 color:{PK["ini"]};font-size:21px;font-weight:800;line-height:72px;
 text-align:center;letter-spacing:.06em;box-shadow:0 6px 18px rgba(0,0,0,.55)}}
{_PM}::before,{_PM}::after{{margin-top:4px;font-size:.72rem;font-weight:600;letter-spacing:.12em;
 font-variant-numeric:tabular-nums}}
{_PM}::before{{order:1}}
{_PM}::after{{order:2}}
@media (max-width:640px){{
{_P}{{padding:80px 6px 10px!important;border-radius:14px!important;font-size:.76rem!important}}
{_P}::before{{top:12px;width:60px;height:60px;line-height:60px;font-size:18px}}
{_PM}{{left:4px;right:4px;bottom:9px}}
}}'''

            def _css_pick(key, nome, url, sel, band="", rec="", alto=150, idade=""):
                cam = _camadas_foto(nome, url)
                ini = iniciais(nome)
                b = f'.st-key-{key} div[data-testid="stButton"]>button'
                # linha de baixo do nome: cartel no ::before e idade (em vermelho) no
                # ::after do container do texto (flex, ver PICK_CSS). O ::before/::after
                # do botao ja sao foto e check. So digitos, hifen, ponto e letras: nao
                # quebra o content.
                sep = " ·" if (rec and idade) else ""
                cartel = (f'''
{b} div[data-testid="stMarkdownContainer"]::before{{content:"{rec}{sep}"}}
{b} div[data-testid="stMarkdownContainer"]::after{{content:"{idade}"}}'''
                          if (rec or idade) else "")
                # estado real + o oposto, que o toque liga na hora (ver PICK_JS)
                cores = (_cores_pick(f".st-key-{key}", sel, band, rec, idade)
                         + _cores_pick(f'.st-key-{key}[data-pk="{"off" if sel else "on"}"]',
                                       not sel, band, rec, idade, oposto=True))
                return f'''
{b}{{height:{alto}px}}
{b}::before{{content:{'""' if cam else f'"{ini}"'};background:{cam or PK["foto_vazia"]}}}
{cores}{cartel}
@media (max-width:640px){{{b}{{height:{alto - 6}px}}}}'''

            # ── Últimas lutas: setinha embaixo de cada confronto ───────────────
            # <details> nativo: abre/fecha no navegador, sem rerun do Streamlit,
            # e não disputa o clique com o botão do palpite. HTML numa linha só:
            # indentação ou linha em branco viram bloco de código no markdown.
            import html as _html
            _HX_TIT = {"V": "Vitória", "D": "Derrota", "E": "Empate", "NC": "Sem resultado"}

            def _hx_chips(hist):
                if not hist:
                    return '<span class="hx-vazio">—</span>'
                return "".join(
                    f'<span class="hx-b hx-{h["r"].lower()}" title="{_HX_TIT.get(h["r"], "")}'
                    f' · {_html.escape(h.get("op", ""))}">{h["r"]}</span>'
                    for h in hist
                )

            def _hx_col(nome, hist):
                linhas = "".join(
                    f'<div class="hx-row"><span class="hx-b hx-{h["r"].lower()}">{h["r"]}</span>'
                    f'<div class="hx-tx"><span class="hx-op">{_html.escape(h.get("op", "?"))}</span>'
                    f'<span class="hx-met">{_html.escape(" · ".join(x for x in (h.get("met"), h.get("dt")) if x))}'
                    f'</span></div></div>'
                    for h in hist
                ) or '<div class="hx-sem">Sem lutas registradas na ESPN</div>'
                return f'<div class="hx-col"><div class="hx-nm">{_html.escape(nome)}</div>{linhas}</div>'

            def _hx_html(l1, h1, l2, h2):
                return (
                    '<details class="hx"><summary>'
                    f'<span class="hx-form">{_hx_chips(h1)}</span>'
                    '<span class="hx-btn"><span class="hx-txt">Últimas lutas</span>'
                    '<span class="hx-chev"></span></span>'
                    f'<span class="hx-form">{_hx_chips(h2)}</span>'
                    f'</summary><div class="hx-body">{_hx_col(l1, h1)}{_hx_col(l2, h2)}</div></details>'
                )

            HX_CSS = """
.hx{margin:-.35rem 0 .4rem;font-family:inherit}
.hx summary{list-style:none;display:grid;align-items:center;cursor:pointer;
 /* mesmas proporções das colunas dos cards ([1, .17, 1]) pra forma ficar
    centrada embaixo de cada lutador; o botão transborda a coluna do meio */
 grid-template-columns:minmax(0,1fr) minmax(0,.17fr) minmax(0,1fr);column-gap:1rem;padding:6px 0;-webkit-tap-highlight-color:transparent;user-select:none}
.hx summary::-webkit-details-marker{display:none}
.hx summary:focus{outline:none}
.hx summary:focus-visible .hx-btn{box-shadow:0 0 0 2px var(--ufc-red-bright)}
.hx-form{display:flex;justify-content:center;gap:4px}
.hx-btn{justify-self:center;width:max-content;display:inline-flex;align-items:center;gap:8px;padding:5px 12px;border-radius:999px;
 border:1px solid var(--border);color:var(--muted);font-size:.66rem;font-weight:700;
 letter-spacing:.16em;text-transform:uppercase;white-space:nowrap;
 transition:color .15s,border-color .15s,background .15s}
.hx summary:hover .hx-btn,.hx[open] .hx-btn{color:#E6E9EE;border-color:var(--ufc-red-bright);
 background:rgba(255,255,255,.03)}
.hx-chev{width:7px;height:7px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;
 transform:translateY(-2px) rotate(45deg);transition:transform .22s ease}
.hx[open] .hx-chev{transform:translateY(2px) rotate(-135deg)}
.hx-b{display:inline-flex;align-items:center;justify-content:center;min-width:20px;height:20px;
 padding:0 4px;border-radius:6px;font-size:.66rem;font-weight:800;letter-spacing:.02em;
 border:1px solid transparent;flex-shrink:0}
.hx-v{color:#4ADE80;background:rgba(74,222,128,.12);border-color:rgba(74,222,128,.35)}
.hx-d{color:#F87171;background:rgba(248,113,113,.12);border-color:rgba(248,113,113,.35)}
.hx-e,.hx-nc{color:#A1A8B3;background:rgba(161,168,179,.10);border-color:rgba(161,168,179,.30)}
.hx-vazio{color:var(--muted);font-size:.8rem}
.hx-body{display:grid;grid-template-columns:1fr 1fr;gap:10px;padding:6px 0 4px}
.hx[open] .hx-body{animation:hx-in .24s cubic-bezier(.2,.7,.2,1)}
@keyframes hx-in{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}}
.hx-col{min-width:0;padding:10px 12px;border-radius:12px;border:1px solid var(--border);
 background:linear-gradient(180deg,rgba(30,36,48,.30),rgba(12,15,20,.18))}
.hx-nm{font-size:.66rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;
 color:var(--muted);margin-bottom:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hx-row{display:flex;align-items:center;gap:10px;padding:7px 0}
.hx-row+.hx-row{border-top:1px solid rgba(255,255,255,.06)}
.hx-tx{display:flex;flex-direction:column;min-width:0;line-height:1.25}
.hx-op{font-size:.84rem;font-weight:600;color:#E6E9EE;overflow-wrap:anywhere}
.hx-met{font-size:.7rem;color:var(--muted)}
.hx-sem{font-size:.78rem;color:var(--muted);padding:6px 0}
/* ── Celular ──────────────────────────────────────────────────────────
   O Streamlit empilha colunas abaixo de 640px (min-width:100% + wrap), o
   que deixava cada confronto com ~600px de altura. Na linha do palpite
   (a que contém os botões st-key-pk*) os dois lutadores ficam lado a lado
   e o VS vira uma faixa estreita. :has() roda em iOS 15.4+ / Chrome 105+. */
@media (max-width:640px){
 div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk"]){flex-wrap:nowrap!important;gap:6px!important}
 div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk"])>div[data-testid="stColumn"]{
  min-width:0!important;width:auto!important;flex:1 1 0!important}
 div[data-testid="stHorizontalBlock"]:has([class*="st-key-pk"])>div[data-testid="stColumn"]:nth-child(2){
  flex:0 0 20px!important}
 .pick-vs{height:146px;font-size:.72rem}
 .pick-head{margin:16px 0 8px}
 /* mesma grade do confronto; no meio só a setinha num círculo */
 .hx summary{grid-template-columns:minmax(0,1fr) 20px minmax(0,1fr);column-gap:6px}
 .hx-btn{width:30px;height:30px;padding:0;justify-content:center;gap:0}
 .hx-txt{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
 .hx-chev{transform:translateY(-1px) rotate(45deg)}
 .hx[open] .hx-chev{transform:translateY(1px) rotate(-135deg)}
 .hx-b{min-width:18px;height:18px;font-size:.62rem;border-radius:5px}
 .hx-form{gap:3px}
 /* histórico: cada coluna embaixo do seu lutador, compacto */
 /* 32px = 6 + faixa do VS (20) + 6: cada coluna fica alinhada ao seu card */
 .hx-body{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:6px 32px}
 .hx-col{padding:8px 9px;border-radius:10px}
 .hx-nm{font-size:.6rem;letter-spacing:.1em}
 .hx-row{gap:7px;padding:6px 0;align-items:flex-start}
 .hx-row .hx-b{margin-top:1px}
 .hx-op{font-size:.74rem}
 .hx-met{font-size:.62rem}
}
@media (prefers-reduced-motion:reduce){.hx-chev,.hx[open] .hx-body{transition:none;animation:none}}
"""

            _css_cards = []
            for _, luta in lutas.iterrows():
                lid = int(luta["id"])
                l1, l2 = str(luta["lutador_1"]).strip(), str(luta["lutador_2"]).strip()
                tipo = str(luta["tipo"]).strip().upper()
                f1_url = str(luta.get("foto_1", "") or "").strip()
                f2_url = str(luta.get("foto_2", "") or "").strip()
                b1_url = str(luta.get("band_1", "") or "").strip()
                b2_url = str(luta.get("band_2", "") or "").strip()
                r1, i1 = fmt_cartel(luta.get("rec_1", "")), fmt_idade(luta.get("nasc_1", ""))
                r2, i2 = fmt_cartel(luta.get("rec_2", "")), fmt_idade(luta.get("nasc_2", ""))
                # os dois cards da luta com a mesma altura, mesmo se só um tiver cartel/idade
                alto = 166 if (r1 or r2 or i1 or i2) else 150
                todos_lutadores.extend([l1, l2])
                confrontos.append((lid, l1, l2))
                tag_class, tag_label = tag_map.get(tipo, ("", "FIGHT"))

                skey = f"pick_{lid}"
                if skey not in st.session_state:
                    st.session_state[skey] = None

                _f2esp = bool(cfg.get("f2_especial", False))
                pts = 2 if (tag_class == "main" or (tag_class == "co-main" and _f2esp)) else 1
                st.markdown(
                    f'''<div class="pick-head">
                  <span class="pick-tag {tag_class}">{tag_label}</span>
                  <span class="pick-pts">{pts} {"PONTOS" if pts > 1 else "PONTO"}</span>
                </div>''',
                    unsafe_allow_html=True,
                )

                ca, cv, cb = st.columns([1, 0.17, 1])
                with ca:
                    if st.button(l1, key=f"pk{lid}a", use_container_width=True):
                        st.session_state[skey] = l1
                with cv:
                    st.markdown('<div class="pick-vs">VS</div>', unsafe_allow_html=True)
                with cb:
                    if st.button(l2, key=f"pk{lid}b", use_container_width=True):
                        st.session_state[skey] = l2

                h1 = parse_hist(luta.get("hist_1", ""))
                h2 = parse_hist(luta.get("hist_2", ""))
                if h1 or h2:
                    st.markdown(_hx_html(l1, h1, l2, h2), unsafe_allow_html=True)

                sel = st.session_state[skey]
                _css_cards.append(_css_pick(f"pk{lid}a", l1, f1_url, sel == l1, b1_url, r1, alto, i1))
                _css_cards.append(_css_pick(f"pk{lid}b", l2, f2_url, sel == l2, b2_url, r2, alto, i2))
                palpites_usuario[lid] = sel

            # Um unico <style> no fim: o CSS ja enxerga o clique desta mesma execucao,
            # entao nao precisa de um segundo reload so para repintar o selecionado.
            st.markdown("<style>" + HX_CSS + PICK_CSS + "".join(_css_cards) + "</style>", unsafe_allow_html=True)

            st.markdown('<div class="section-title">Bônus da Noite</div>', unsafe_allow_html=True)

            # ── Bônus: dois botões lado a lado que abrem a escolha (st.popover) ──
            # Fechado ocupa uma linha; o botão mostra o que foi escolhido. Dentro,
            # chips (st.pills): Luta da noite = um chip por luta; Performance = um
            # par de chips por luta, pra escolher já vendo o adversário.
            def _sobrenome(nome):
                partes = nome.split()
                if len(partes) >= 2 and partes[-1].rstrip(".").upper() in ("JR", "SR", "II", "III", "IV"):
                    return " ".join(partes[-2:])
                return partes[-1] if partes else nome

            _ids = [c[0] for c in confrontos]
            _por_id = {c[0]: c for c in confrontos}
            # card trocado (luta ou lutador sumiu): esquece a escolha antiga
            if st.session_state.get("bonus_fotn") not in _ids:
                st.session_state["bonus_fotn"] = None
            for _lid, _a, _b in confrontos:
                if st.session_state.get(f"bonus_potn_{_lid}") not in (_a, _b, None):
                    st.session_state[f"bonus_potn_{_lid}"] = None

            def _so_um_potn(lid_escolhido):
                """Performance é um lutador só: marcar um chip desmarca os das outras lutas."""
                if st.session_state.get(f"bonus_potn_{lid_escolhido}"):
                    for _o in _ids:
                        if _o != lid_escolhido:
                            st.session_state[f"bonus_potn_{_o}"] = None
                st.session_state["bx_potn"] = False  # escolheu: fecha o painel

            def _fechar_fotn():
                st.session_state["bx_fotn"] = False  # escolheu: fecha o painel

            fotn_lid = st.session_state.get("bonus_fotn")
            potn_nome = next((st.session_state.get(f"bonus_potn_{_l}") for _l in _ids
                              if st.session_state.get(f"bonus_potn_{_l}")), None)
            fotn_txt = (f"{_sobrenome(_por_id[fotn_lid][1])} x {_sobrenome(_por_id[fotn_lid][2])}"
                        if fotn_lid else "Luta da noite")
            potn_txt = potn_nome or "Performance"

            with st.container(horizontal=True, gap="small", wrap=False):
                # on_change="rerun" faz o popover guardar aberto/fechado no session_state,
                # o que permite fechá-lo pelo callback da escolha
                with st.popover(fotn_txt, icon="🌟", width="stretch", key="bx_fotn", on_change="rerun"):
                    st.markdown('<div class="bx-tit">Luta da noite <span>+2 pts</span></div>',
                                unsafe_allow_html=True)
                    st.pills("Luta da noite", _ids, key="bonus_fotn", label_visibility="collapsed",
                             on_change=_fechar_fotn,
                             format_func=lambda l: f"{_sobrenome(_por_id[l][1])} x {_sobrenome(_por_id[l][2])}")
                with st.popover(potn_txt, icon="⚡", width="stretch", key="bx_potn", on_change="rerun"):
                    st.markdown('<div class="bx-tit">Performance da noite <span>+1 pt</span></div>',
                                unsafe_allow_html=True)
                    for _lid, _a, _b in confrontos:
                        st.pills(f"Performance {_lid}", [_a, _b], key=f"bonus_potn_{_lid}",
                                 label_visibility="collapsed", on_change=_so_um_potn, args=(_lid,))

            # legenda do botão (pontos ou "escolhido") e destaque quando há escolha
            def _css_bx(key, escolhido, pts):
                borda = PK["borda_sel"] if escolhido else PK["borda"]
                fundo = PK["fundo_sel"] if escolhido else PK["fundo"]
                texto = PK["txt_sel"] if escolhido else PK["bx_txt"]
                leg = f"✓ +{pts} se acertar" if escolhido else f"Vale +{pts}"
                return f'''
.st-key-{key} button{{min-height:58px;padding:8px 12px!important;border-radius:14px!important;
 border:1.5px solid {borda}!important;background:{fundo}!important;color:{texto}!important;
 clip-path:none!important;font-family:inherit!important;box-shadow:none!important;
 justify-content:space-between;text-align:left}}
.st-key-{key} button p{{font-weight:700;font-size:.84rem;letter-spacing:.02em;white-space:nowrap;
 overflow:hidden;text-overflow:ellipsis}}
.st-key-{key} button div[data-testid="stMarkdownContainer"]{{min-width:0;overflow:hidden}}
.st-key-{key} button div[data-testid="stMarkdownContainer"]::after{{content:"{leg}";display:block;
 font-size:.66rem;font-weight:600;letter-spacing:.06em;margin-top:2px;
 white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
 color:{"var(--sel-leg)" if escolhido else "var(--muted)"}}}'''

            st.markdown(
                "<style>"
                + _css_bx("bx_fotn", bool(fotn_lid), "2 pts")
                + _css_bx("bx_potn", bool(potn_nome), "1 pt")
                + """
/* os dois botões do bônus com a mesma largura, lado a lado até no celular */
.st-key-bx_fotn,.st-key-bx_potn{flex:1 1 0!important;min-width:0!important;width:auto!important}
.st-key-bx_fotn button,.st-key-bx_potn button{width:100%}
.bx-tit{font-size:.68rem;font-weight:700;letter-spacing:.16em;text-transform:uppercase;
 color:var(--muted);padding:2px 0 4px}
/* o Streamlit põe margin-bottom negativa no último bloco do markdown */
div:has(> .bx-tit){margin-bottom:0!important}
.bx-tit span{color:var(--ufc-red-bright);margin-left:6px}
div[data-testid="stPopoverBody"] div[data-testid="stVerticalBlock"]{gap:.45rem}
div[data-testid="stPopoverBody"] [data-testid="stButtonGroup"] button{border-radius:999px}
"""
                + "</style>",
                unsafe_allow_html=True,
            )

            st.markdown("---")
            if st.button("✅ ENVIAR PALPITES"):
                nome_limpo = nome_usuario.strip()
                _faltando = [lid for lid, pal in palpites_usuario.items() if not pal]
                if not nome_limpo:
                    st.error("Informe seu nome.")
                elif _faltando:
                    st.error(f"Faltam {len(_faltando)} luta(s) sem palpite. "
                             "Clique no lutador que você acha que vence em cada uma.")
                else:
                    if fotn_lid:
                        f1v, f2v = _por_id[fotn_lid][1], _por_id[fotn_lid][2]
                    else:
                        f1v, f2v = "", ""
                    p1v = potn_nome or ""

                    # a tela roda isolada e não refaz o status a cada toque: confere
                    # de novo se ainda está aberto antes de gravar
                    load_config.clear()
                    _salvou = False
                    try:
                        if status_bolao(load_config()) != "ABERTO":
                            raise RuntimeError("o bolão fechou enquanto você palpitava")
                        # Apaga os palpites antigos desse nome (case-insensitive)
                        sb.table("palpites").delete().ilike("nome", nome_limpo).execute()
                        # Insere os novos
                        rows = [{
                            "nome": nome_limpo,
                            "luta_id": lid,
                            "palpite": pal,
                            "fotn_1": f1v, "fotn_2": f2v,
                            "potn_1": p1v, "potn_2": "",
                        } for lid, pal in palpites_usuario.items()]
                        sb.table("palpites").insert(rows).execute()
                        invalidate_cache()
                        # recarrega a página inteira (o ranking vê o envio na hora);
                        # a mensagem e o gong saem logo abaixo, nessa nova execução
                        st.session_state["_enviado"] = nome_limpo
                        _salvou = True
                    except Exception as e:
                        st.error(f"Erro ao salvar: {e}")
                    if _salvou:
                        st.rerun()

            _enviado = st.session_state.pop("_enviado", None)
            if _enviado:
                st.success(f"🥊 Palpites de **{_enviado}** salvos com sucesso!")
                # Som de gong (Web Audio API — sem dependências)
                components.html("""
                    <script>
                    try {
                      const ctx = new (window.AudioContext || window.webkitAudioContext)();
                      const now = ctx.currentTime;
                      // Gong principal: oscilador com decay longo + harmônicos
                      const freqs = [110, 220, 330, 440];
                      freqs.forEach((f, i) => {
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'sine';
                        osc.frequency.value = f;
                        gain.gain.setValueAtTime(0, now);
                        gain.gain.linearRampToValueAtTime(0.25 / (i+1), now + 0.01);
                        gain.gain.exponentialRampToValueAtTime(0.001, now + 2.5);
                        osc.connect(gain).connect(ctx.destination);
                        osc.start(now);
                        osc.stop(now + 2.5);
                      });
                    } catch(e) {}
                    </script>
                    """, height=0)
                st.balloons()

        # Seleção na hora do toque: marca o card tocado com data-pk="on" e o
        # adversário com "off"; o CSS de cada card já traz esse estado pronto.
        # components.html é iframe da mesma origem, então alcança a página.
        # O clique segue normal pro Streamlit, que confirma em seguida.
        st.markdown('<div class="pk-js-mark"></div><style>'
                    'div[data-testid="stElementContainer"]:has(.pk-js-mark),'
                    'div[data-testid="stElementContainer"]:has(.pk-js-mark)+div[data-testid="stElementContainer"]'
                    '{display:none}</style>', unsafe_allow_html=True)
        components.html(PICK_JS, height=0)
        _tela_palpites()

# ============== RANKING ==============
# Ranking ao vivo: a cada 60s puxa os resultados da ESPN e redesenha só esta aba
@st.fragment(run_every=60)
def _tela_ranking():
    sincronizar_espn()
    lutas_df = load_lutas()
    palpites_df = load_palpites()
    resultados_df = load_resultados()
    cfg = load_config()

    ranking = calcular_ranking(palpites_df, lutas_df, resultados_df, cfg)

    if ranking.empty:
        st.info("O ranking aparece após o admin inserir os primeiros resultados.")
        if not palpites_df.empty:
            st.caption(f"Participantes confirmados: **{palpites_df['nome'].nunique()}**")
    else:
        # ── Progresso do evento: quantas lutas já foram apuradas + qual vem agora ──
        validos = resultados_df["vencedor_real"].astype(str).str.strip().str.upper()
        feitos_ids = set(resultados_df.loc[~validos.isin(["", "SELECIONE", "NONE", "NAN"]),
                                           "luta_id"].astype(int))
        ids_card = set(lutas_df["id"].astype(int))
        total_lutas = len(ids_card)
        apuradas = len(feitos_ids & ids_card)
        if total_lutas and apuradas < total_lutas:
            pend = lutas_df[~lutas_df["id"].astype(int).isin(feitos_ids)]
            # cronológico: prelim (ordem maior) acontece antes da principal (ordem 1)
            prox = pend.sort_values("ordem", ascending=False, na_position="last").iloc[0]
            prox_txt = f'Agora: {prox["lutador_1"]} vs {prox["lutador_2"]}'
        else:
            prox_txt = "Evento encerrado"
        pct = int(apuradas / total_lutas * 100) if total_lutas else 0
        st.markdown(
            f'<div class="rk-progress">'
            f'<div class="rk-progress-txt"><span>{apuradas} de {total_lutas} lutas apuradas</span>'
            f'<span class="rk-next">{prox_txt}</span></div>'
            f'<div class="rk-bar"><div class="rk-bar-fill" style="width:{pct}%"></div></div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        # ── Pódio top 3 (2º à esquerda, 1º no centro, 3º à direita) ──
        def _iniciais(nome):
            partes = [p for p in str(nome).split() if p]
            if not partes: return "?"
            if len(partes) >= 2: return (partes[0][0] + partes[-1][0]).upper()
            return partes[0][:2].upper()

        medals = {1:"🥇", 2:"🥈", 3:"🥉"}
        top3 = ranking.head(3).to_dict("records")
        ordem_podio = [1, 0, 2] if len(top3) == 3 else list(range(len(top3)))
        itens = ""
        for idx in ordem_podio:
            r = top3[idx]
            pos = int(r["Pos"])
            itens += (
                f'<div class="podio-item p{pos}">'
                f'<div class="podio-ava">{_iniciais(r["Nome"])}'
                f'<span class="podio-medal">{medals[pos]}</span></div>'
                f'<div class="podio-nome">{r["Nome"]}</div>'
                f'<div class="podio-pts">{int(r["Pontos"])} pts</div>'
                f'</div>'
            )
        st.markdown(f'<div class="podio">{itens}</div>', unsafe_allow_html=True)

        # ── Tabela: coluna de bônus (FOTN/POTN) no lugar dos F1/F2 crípticos ──
        bonus_def = bool(str(cfg.get("fotn_1", "")).strip() or str(cfg.get("potn_1", "")).strip())
        rows = ""
        for _, r in ranking.iterrows():
            pos = int(r["Pos"])
            cls = f"top-{pos}" if pos <= 3 else ""
            if bonus_def:
                b = int(r.get("Bonus", 0))
                bonus_td = f'<td class="rk-bonus on">+{b}</td>' if b > 0 else '<td class="rk-bonus">0</td>'
            else:
                bonus_td = '<td class="rk-bonus">–</td>'
            rows += (
                f'<tr class="{cls}">'
                f'<td class="rk-pos">{pos}º</td>'
                f'<td>{r["Nome"]}</td>'
                f'<td style="text-align:center">{int(r["Pontos"])}</td>'
                f'<td style="text-align:center">{int(r["Acertos"])}</td>'
                f'{bonus_td}'
                f'</tr>'
            )
        st.markdown(
            f'<table class="rank-table">'
            f'<thead><tr>'
            f'<th>POS</th><th>NOME</th>'
            f'<th style="text-align:center">PTS</th>'
            f'<th style="text-align:center">ACERTOS</th>'
            f'<th style="text-align:center">BÔNUS</th>'
            f'</tr></thead><tbody>{rows}</tbody></table>',
            unsafe_allow_html=True,
        )
        st.caption("Desempate: Pts › Acertos › Luta 1 › Luta 2 › ... › Nome · Bônus = Luta/Performance da Noite")

        st.markdown("---")
        st.markdown('<div class="admin-section">🔍 VAR · Histórico</div>', unsafe_allow_html=True)
        opc = ["— Selecione —"] + sorted(ranking["Nome"].tolist())
        membro = st.selectbox("Participante", opc, label_visibility="collapsed")
        if membro != "— Selecione —":
            user_p = palpites_df[palpites_df["nome"] == membro]
            var_df = pd.merge(
                user_p,
                lutas_df[["id","lutador_1","lutador_2","ordem"]].rename(columns={"id":"luta_id"}),
                on="luta_id", how="left",
            )
            # ordem do card (ordem -> luta_id como desempate), nunca a ordem do banco
            var_df = var_df.sort_values(["ordem","luta_id"], na_position="last").reset_index(drop=True)
            var_df["Combate"] = var_df["lutador_1"] + " vs " + var_df["lutador_2"]
            # Tabela HTML estilizada (em vez de st.dataframe)
            hist_rows = ""
            for _, hr in var_df.iterrows():
                hist_rows += (
                    f'<tr>'
                    f'<td>{hr["Combate"]}</td>'
                    f'<td class="var-pick">{hr["palpite"]}</td>'
                    f'</tr>'
                )
            st.markdown(
                f'<table class="rank-table">'
                f'<thead><tr><th>COMBATE</th><th>VENCEDOR ESCOLHIDO</th></tr></thead>'
                f'<tbody>{hist_rows}</tbody></table>',
                unsafe_allow_html=True,
            )
            primeira = user_p.iloc[0]
            f1 = str(primeira.get("fotn_1","")).strip()
            f2 = str(primeira.get("fotn_2","")).strip()
            p1 = str(primeira.get("potn_1","")).strip()
            txt_f = f"{f1} vs {f2}" if (f1 and f2) else "Não selecionada"
            txt_p = p1 if p1 else "Não selecionado"
            st.info(f"**🌟 FOTN:** {txt_f}")
            st.success(f"**⚡ POTN:** {txt_p}")

with tab_ranking:
    _tela_ranking()

# ============== ADMIN ==============
with tab_admin:
    SENHA = st.secrets.get("admin", {}).get("password", "mvpmma2026")

    if "admin_ok" not in st.session_state:
        st.session_state.admin_ok = False

    if not st.session_state.admin_ok:
        st.markdown('<div class="section-title">🔐 Área Restrita</div>', unsafe_allow_html=True)
        senha = st.text_input("Senha", type="password", placeholder="Senha admin")
        if st.button("ENTRAR"):
            if senha == SENHA:
                st.session_state.admin_ok = True
                st.rerun()
            else:
                st.error("Senha incorreta.")
    else:
        st.markdown('<div class="section-title">🛠️ Painel Admin</div>', unsafe_allow_html=True)

        lutas_adm = load_lutas()
        cfg_adm = load_config()
        res_adm = load_resultados()

        # ----- Tema visual -----
        st.markdown('<div class="admin-section">🎨 Tema Visual</div>', unsafe_allow_html=True)
        tema_atual_cfg = cfg_adm.get("tema") or "ufc"
        tema_keys = list(THEMES.keys())
        tema_labels = [THEMES[k]["label"] for k in tema_keys]
        idx_tema = tema_keys.index(tema_atual_cfg) if tema_atual_cfg in tema_keys else 0
        tema_escolhido_label = st.selectbox(
            "Paleta de cores do site", tema_labels, index=idx_tema, label_visibility="collapsed",
        )
        tema_escolhido = tema_keys[tema_labels.index(tema_escolhido_label)]
        if st.button("💾 Aplicar tema"):
            try:
                sb.table("config").update({"tema": tema_escolhido}).eq("id", 1).execute()
                invalidate_cache()
                st.success(f"Tema alterado para {THEMES[tema_escolhido]['label']}.")
                st.rerun()
            except Exception as e:
                st.error(f"Erro ao salvar tema: {e}")
                st.caption(
                    "Se o erro mencionar 'coluna tema não existe', roda a migração SQL "
                    "(alter table config add column tema text default 'ufc';) e tenta de novo."
                )

        st.markdown("---")

        # ----- Configurações gerais -----
        st.markdown('<div class="admin-section">⚙️ Configurações</div>', unsafe_allow_html=True)
        cc1, cc2 = st.columns(2)
        with cc1:
            abertura_in = st.text_input("Abre em (BRT)",
                                        value=cfg_adm.get("abertura",""),
                                        placeholder="DD/MM/AAAA HH:MM")
        with cc2:
            fechamento_in = st.text_input("Fecha em (BRT)",
                                          value=cfg_adm.get("fechamento",""),
                                          placeholder="DD/MM/AAAA HH:MM")
        bloq_flag = st.checkbox("🚫 Bloquear palpites AGORA", value=bool(cfg_adm.get("bloqueado", False)))
        f2_flag = bool(cfg_adm.get("f2_especial", False))  # mantido pra compatibilidade, mas oculto

        st.markdown("---")

        # ----- Editor de Card -----
        st.markdown('<div class="admin-section">✏️ Editar Card do Evento</div>', unsafe_allow_html=True)
        st.caption("⚠️ Alterar lutas APAGA todos os palpites e resultados antigos.")

        # ===== RESULTADOS AUTOMÁTICOS (ESPN) =====
        with st.expander("📡 Resultados automáticos (ESPN)", expanded=False):
            st.caption("Com o site aberto por qualquer pessoa, o app confere a ESPN a cada minuto e "
                       "preenche sozinho o vencedor das lutas encerradas. Resultado marcado à mão "
                       "nunca é trocado. O ID é gravado sozinho ao importar o card da ESPN.")
            ea1, ea2 = st.columns([3, 2])
            with ea1:
                evid_cfg = st.text_input("ID do evento na ESPN",
                                         value=str(cfg_adm.get("espn_evento") or ""),
                                         placeholder="600060734", key="espn_auto_id")
            with ea2:
                auto_on = st.checkbox("Sincronizar sozinho",
                                      value=cfg_adm.get("espn_auto") is not False, key="espn_auto_on")
            es1, es2 = st.columns(2)
            with es1:
                if st.button("💾 Salvar", key="espn_auto_salvar"):
                    import re as _re
                    m = _re.search(r"/id/(\d+)", evid_cfg) or _re.search(r"^\s*(\d+)\s*$", evid_cfg or "")
                    try:
                        sb.table("config").update({"espn_evento": m.group(1) if m else "",
                                                   "espn_auto": bool(auto_on)}).eq("id", 1).execute()
                        invalidate_cache()
                        st.success("Salvo.")
                    except Exception as e:
                        st.error(f"Erro: {e} — rode migracao_espn_auto.sql no Supabase.")
            with es2:
                if st.button("🔄 Sincronizar agora", key="espn_auto_ja"):
                    r = sincronizar_espn(forcar=True)
                    if r["ok"]:
                        st.success(r["msg"])
                        for n in r.get("novos", []):
                            st.caption(f"Luta {n['luta_id']}: {n['vencedor_real']}")
                    else:
                        st.warning("Sem ID do evento salvo." if r["msg"] == "desligado" else r["msg"])

        # ===== IMPORT VIA CSV/COLA =====
        # ===== IMPORT VIA ESPN (experimental) =====
        with st.expander("🌐 Importar da ESPN", expanded=False):
            st.caption(
                "Cole a URL do fightcenter ou só o ID do evento. "
                "Ex: espn.com/mma/fightcenter/_/id/**600060734**/league/ufc"
            )
            espn_in = st.text_input(
                "URL ou ID do evento",
                placeholder="600060734",
                key="espn_evt",
                label_visibility="collapsed",
            )

            def _espn_id(txt):
                import re
                m = re.search(r"/id/(\d+)", txt) or re.search(r"^\s*(\d+)\s*$", txt)
                return m.group(1) if m else None

            def _get(u):
                import json, urllib.request
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=12) as r:
                    return json.loads(r.read().decode("utf-8"))

            def _foto_por_id(aid):
                """Atleta novo às vezes vem sem headshot no perfil, mas a foto já existe
                no CDN pelo ID (ex.: Asaf Chopurov, 5454811). Só devolve se a imagem responde."""
                import urllib.request
                if not aid:
                    return ""
                u = f"https://a.espncdn.com/i/headshots/mma/players/full/{aid}.png"
                try:
                    req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        ok = r.status == 200 and r.headers.get("Content-Type", "").startswith("image")
                    return u if ok else ""
                except Exception:
                    return ""  # 404 = ainda não tem foto

            def _cartel_espn(rec_ref):
                """Cartel geral do atleta no formato V-D-E (ex: '4-1-0'). Vazio se não houver."""
                if not rec_ref:
                    return ""
                try:
                    for it in _get(rec_ref).get("items", []):
                        if it.get("type") == "total" or it.get("name") == "overall":
                            return str(it.get("summary") or "").strip()
                except Exception:
                    pass  # sem cartel não derruba o card
                return ""

            # result.name da ESPN -> texto curto em português
            _METODOS = [
                ("unanimous", "Decisão unânime"), ("split", "Decisão dividida"),
                ("majority", "Decisão majoritária"), ("decision", "Decisão"),
                ("ko", "KO/TKO"), ("submission", "Finalização"),
                ("disqual", "Desclassificação"), ("draw", "Empate"),
                ("no-contest", "Sem resultado"), ("overturn", "Sem resultado"),
            ]

            def _historico_espn(aid, n=3):
                """Últimas n lutas do atleta, mais recente primeiro.
                Cada uma: {r: V/D/E/NC, op: adversário, met: método, dt: 'mm/aa'}."""
                if not aid:
                    return []
                try:
                    itens = _get(f"https://sports.core.api.espn.com/v2/sports/mma/athletes/{aid}/eventlog"
                                 ).get("events", {}).get("items", [])
                except Exception:
                    return []
                lutas_h = []
                for it in [i for i in itens if i.get("played")][:n]:
                    try:
                        comp = _get(it["competition"]["$ref"])
                        cs = comp.get("competitors", [])
                        eu = next(c for c in cs if str(c.get("id")) == str(aid))
                        adv = next(c for c in cs if str(c.get("id")) != str(aid))
                        status = comp.get("status", {})
                        if "$ref" in status:
                            status = _get(status["$ref"])
                        res = status.get("result") or {}
                        nome_res = str(res.get("name", "")).lower()
                        met = next((pt for chave, pt in _METODOS if chave in nome_res),
                                   res.get("displayName", ""))
                        if eu.get("winner"):
                            r = "V"
                        elif adv.get("winner"):
                            r = "D"
                        elif "draw" in nome_res:
                            r = "E"
                        else:
                            r = "NC"
                        # finalização mostra round e tempo; decisão não precisa
                        if met and not met.startswith("Decisão") and r in ("V", "D"):
                            per, clk = status.get("period"), status.get("displayClock")
                            if per:
                                met += f" · R{per}" + (f" {clk}" if clk else "")
                        op_nome = "?"
                        if adv.get("athlete", {}).get("$ref"):
                            atl = _get(adv["athlete"]["$ref"])
                            op_nome = atl.get("displayName") or atl.get("fullName") or "?"
                        dt = str(comp.get("date", ""))[:7]  # 'AAAA-MM'
                        dt = f"{dt[5:7]}/{dt[2:4]}" if len(dt) == 7 else ""
                        lutas_h.append({"r": r, "op": op_nome, "met": met, "dt": dt,
                                        "_ord": str(comp.get("date", ""))})
                    except Exception:
                        continue  # uma luta ruim não derruba o histórico
                lutas_h.sort(key=lambda x: x["_ord"], reverse=True)
                for l in lutas_h:
                    del l["_ord"]
                return lutas_h

            def _atleta_espn(c):
                """Um competidor da luta -> (nome, foto, bandeira, cartel, histórico, nascimento)."""
                ath_ref = c.get("athlete", {}).get("$ref")
                nome, foto, band, nasc = "?", "", "", ""
                if ath_ref:
                    try:
                        atleta = _get(ath_ref)
                        nome = atleta.get("fullName") or atleta.get("displayName") or "?"
                        foto = (atleta.get("headshot", {}).get("href", "")
                                or _foto_por_id(atleta.get("id") or c.get("id")))
                        # '1988-09-29T07:00Z' -> '1988-09-29'
                        nasc = str(atleta.get("dateOfBirth") or "")[:10]
                        # A ESPN entrega a bandeira pronta em flag.href.
                        # Se faltar, monta pelo codigo do pais (citizenship).
                        band = (atleta.get("flag") or {}).get("href", "") or ""
                        if not band:
                            cz = str(atleta.get("citizenship") or "").strip().lower()
                            if cz:
                                band = ("https://a.espncdn.com/i/teamlogos/"
                                        f"countries/500/{cz}.png")
                    except Exception:
                        pass  # segue sem foto pra não derrubar o card inteiro
                # o competidor já aponta pro cartel; se faltar, usa o do atleta
                rec_ref = ((c.get("record") or {}).get("$ref")
                           or (f"https://sports.core.api.espn.com/v2/sports/mma/athletes/{c['id']}/records"
                               if c.get("id") else ""))
                return nome, foto, band, _cartel_espn(rec_ref), _historico_espn(c.get("id")), nasc

            def _buscar_card_espn(evid):
                """Busca evento -> lutas -> atletas. Retorna (nome_evento, [lutas]) com foto, bandeira,
                cartel e histórico (hist_1/hist_2 já em JSON, prontos pro banco)."""
                import json
                from concurrent.futures import ThreadPoolExecutor
                base = f"https://sports.core.api.espn.com/v2/sports/mma/leagues/ufc/events/{evid}"
                dados = _get(base)
                nome_evento = dados.get("name", "Evento ESPN")
                competitions = dados.get("competitions", [])

                # São ~10 chamadas por atleta (perfil, cartel, 3 lutas com status e
                # adversário), ~250 por card; em paralelo fica em poucos segundos.
                # map() preserva a ordem.
                with ThreadPoolExecutor(max_workers=16) as ex:
                    comps = list(ex.map(lambda r: _get(r["$ref"]), competitions))
                    comps = [c for c in comps if len(c.get("competitors", [])) >= 2]
                    competidores = [c for comp in comps for c in comp["competitors"][:2]]
                    atletas = list(ex.map(_atleta_espn, competidores))

                lutas = []
                for i, comp in enumerate(comps):
                    (n1, f1, b1, r1, h1, d1), (n2, f2, b2, r2, h2, d2) = atletas[2 * i], atletas[2 * i + 1]
                    lutas.append({
                        "l1": n1, "l2": n2,
                        "foto_1": f1, "foto_2": f2,
                        "band_1": b1, "band_2": b2,
                        "rec_1": r1, "rec_2": r2,
                        "hist_1": json.dumps(h1, ensure_ascii=False) if h1 else "",
                        "hist_2": json.dumps(h2, ensure_ascii=False) if h2 else "",
                        "nasc_1": d1, "nasc_2": d2,
                        "peso": comp.get("type", {}).get("text", ""),
                        # 'main' = card principal; 'prelims1'/'prelims2' = preliminares
                        "segmento": str((comp.get("cardSegment") or {}).get("name", "")),
                        "data": comp.get("date", ""),
                    })

                # ESPN lista em ordem crescente (prelim -> main). Invertemos p/ main event vir 1º.
                lutas.reverse()
                return nome_evento, lutas

            def _tipo_espn(i, l):
                """1ª luta = F1, 2ª = F2; o resto segue o segmento da ESPN
                (card principal ou preliminar). Sem segmento, vira PRELIM."""
                if i == 0:
                    return "F1"
                if i == 1:
                    return "F2"
                return "PRINCIPAL" if l.get("segmento") == "main" else "PRELIM"

            cb1, cb2, cb3 = st.columns(3)
            with cb1:
                buscar = st.button("🔎 Buscar card")
            with cb2:
                importar = st.button("🚀 IMPORTAR (ESPN)")
            with cb3:
                # Só completa cartel, últimas lutas e idade do card atual (casando
                # pelo nome); não apaga palpites nem lutas.
                so_cartel = st.button("📊 Atualizar cartéis",
                                      help="Preenche foto, bandeira, cartel (V-D-E), últimas lutas e "
                                           "idade do card atual sem zerar os palpites")

            if so_cartel:
                evid = _espn_id(espn_in or "")
                if not evid:
                    st.error("Não achei o ID. Cole a URL completa ou só o número.")
                else:
                    try:
                        with st.spinner(f"Buscando fotos, cartéis, últimas lutas e idades do evento {evid}…"):
                            _, lutas_espn = _buscar_card_espn(evid)
                        # nome -> (cartel, histórico, nascimento, foto, bandeira)
                        dados_por_nome = {}
                        for l in lutas_espn:
                            for lado in ("1", "2"):
                                dados_por_nome[l[f"l{lado}"].strip().upper()] = (
                                    l[f"rec_{lado}"], l[f"hist_{lado}"], l[f"nasc_{lado}"],
                                    l[f"foto_{lado}"], l.get(f"band_{lado}", ""))
                        # segmento da luta (principal/preliminar), pelo nome de qualquer lado
                        seg_por_nome = {}
                        for l in lutas_espn:
                            for k in ("l1", "l2"):
                                seg_por_nome[l[k].strip().upper()] = l.get("segmento", "")
                        atuais = load_lutas()
                        n_ok, n_fotos, sem_par = 0, 0, []
                        for _, lt in atuais.iterrows():
                            upd = {}
                            for lado in ("1", "2"):
                                nm = str(lt[f"lutador_{lado}"]).strip()
                                rec, hist, nasc, foto, band = dados_por_nome.get(nm.upper(), ("",) * 5)
                                # A ESPN às vezes só põe a foto dias depois do card sair.
                                # Troca só se veio uma e é diferente; foto que não é da
                                # ESPN (colada à mão no CSV) fica.
                                for col, novo in ((f"foto_{lado}", foto), (f"band_{lado}", band)):
                                    atual = str(lt.get(col, "") or "").strip()
                                    if novo and novo != atual and (not atual or "espncdn.com" in atual):
                                        upd[col] = novo
                                        if col.startswith("foto"):
                                            n_fotos += 1
                                if rec:
                                    upd[f"rec_{lado}"] = rec
                                if hist:
                                    upd[f"hist_{lado}"] = hist
                                if nasc:
                                    upd[f"nasc_{lado}"] = nasc
                                if not (rec or hist or nasc or foto):
                                    sem_par.append(nm)
                                else:
                                    n_ok += 1
                            # F1/F2 são escolha do admin; só corrige principal x preliminar
                            tipo_at = str(lt.get("tipo", "")).strip().upper()
                            seg = (seg_por_nome.get(str(lt["lutador_1"]).strip().upper())
                                   or seg_por_nome.get(str(lt["lutador_2"]).strip().upper()) or "")
                            if tipo_at in ("PRINCIPAL", "PRELIM") and seg:
                                novo = "PRINCIPAL" if seg == "main" else "PRELIM"
                                if novo != tipo_at:
                                    upd["tipo"] = novo
                            if upd:
                                sb.table("lutas").update(upd).eq("id", int(lt["id"])).execute()
                        try:
                            sb.table("config").update({"espn_evento": evid}).eq("id", 1).execute()
                        except Exception:
                            pass  # banco sem migracao_espn_auto.sql
                        invalidate_cache()
                        st.success(f"✅ {n_ok} lutadores atualizados"
                                   + (f" · {n_fotos} foto(s) nova(s)." if n_fotos else "."))
                        if sem_par:
                            st.caption("Sem dados (nome não bate com a ESPN ou ela não tem): "
                                       + ", ".join(sem_par))
                    except Exception as e:
                        st.error(f"Erro ao atualizar cartéis: {e}")
                        if "rec_" in str(e) or "hist_" in str(e) or "nasc_" in str(e):
                            st.caption("Falta migração: rode `migracao_cartel.sql`, "
                                       "`migracao_historico.sql` e `migracao_idade.sql` no Supabase.")

            if buscar or importar:
                evid = _espn_id(espn_in or "")
                if not evid:
                    st.error("Não achei o ID. Cole a URL completa ou só o número.")
                else:
                    try:
                        with st.spinner(f"Consultando evento {evid} e seus lutadores…"):
                            nome_evt, lutas_espn = _buscar_card_espn(evid)
                    except Exception as e:
                        st.error(f"Erro ao consultar a ESPN: {e}")
                        lutas_espn = None

                    if lutas_espn is not None:
                        if not lutas_espn:
                            st.warning("Evento encontrado mas sem lutas listadas ainda.")
                        else:
                            n_fotos = sum(1 for l in lutas_espn if l["foto_1"]) + sum(1 for l in lutas_espn if l["foto_2"])
                            st.success(f"**{nome_evt}** — {len(lutas_espn)} lutas · {n_fotos}/{len(lutas_espn)*2} fotos encontradas")
                            rows_pv = ""
                            for i, l in enumerate(lutas_espn):
                                tipo_auto = _tipo_espn(i, l)
                                f1_ok = (("📷" if l["foto_1"] else "—") + ("🏳" if l.get("band_1") else "")
                                         + (f' <small>{info_lutador(l.get("rec_1"), l.get("nasc_1"))}</small>'
                                            if l.get("rec_1") or l.get("nasc_1") else ""))
                                f2_ok = (("📷" if l["foto_2"] else "—") + ("🏳" if l.get("band_2") else "")
                                         + (f' <small>{info_lutador(l.get("rec_2"), l.get("nasc_2"))}</small>'
                                            if l.get("rec_2") or l.get("nasc_2") else ""))
                                rows_pv += (
                                    f'<tr><td>{i+1}</td><td>{l["l1"]} {f1_ok}</td><td>{l["l2"]} {f2_ok}</td>'
                                    f'<td>{l["peso"]}</td><td>{tipo_auto}</td></tr>'
                                )
                            st.markdown(
                                '<table class="rank-table"><thead><tr>'
                                '<th>#</th><th>Lutador 1</th><th>Lutador 2</th><th>Categoria</th><th>Tipo</th>'
                                f'</tr></thead><tbody>{rows_pv}</tbody></table>',
                                unsafe_allow_html=True,
                            )

                            if importar:
                                validas = [{
                                    "id": i + 1,
                                    "lutador_1": l["l1"],
                                    "lutador_2": l["l2"],
                                    "tipo": _tipo_espn(i, l),
                                    "ordem": i + 1,
                                    "foto_1": l["foto_1"],
                                    "foto_2": l["foto_2"],
                                    "band_1": l.get("band_1", ""),
                                    "band_2": l.get("band_2", ""),
                                    "rec_1": l.get("rec_1", ""),
                                    "rec_2": l.get("rec_2", ""),
                                    "hist_1": l.get("hist_1", ""),
                                    "hist_2": l.get("hist_2", ""),
                                    "nasc_1": l.get("nasc_1", ""),
                                    "nasc_2": l.get("nasc_2", ""),
                                } for i, l in enumerate(lutas_espn)]
                                try:
                                    sb.table("resultados").delete().neq("luta_id", 0).execute()
                                    sb.table("palpites").delete().neq("id", 0).execute()
                                    sb.table("lutas").delete().neq("id", 0).execute()
                                    try:
                                        sb.table("lutas").insert(validas).execute()
                                    except Exception as e_ins:
                                        # banco sem as migrações de cartel/histórico:
                                        # grava sem as colunas novas
                                        if not any(c in str(e_ins) for c in ("rec_", "hist_", "nasc_")):
                                            raise
                                        for v in validas:
                                            for col in ("rec_1", "rec_2", "hist_1", "hist_2", "nasc_1", "nasc_2"):
                                                v.pop(col, None)
                                        sb.table("lutas").insert(validas).execute()
                                    sb.table("config").update({
                                        "fotn_1": "", "fotn_2": "", "potn_1": "", "potn_2": "",
                                    }).eq("id", 1).execute()
                                    # liga os resultados automáticos neste evento
                                    try:
                                        sb.table("config").update({"espn_evento": evid}).eq("id", 1).execute()
                                    except Exception:
                                        pass  # banco sem migracao_espn_auto.sql
                                    invalidate_cache()
                                    st.success(
                                        f"✅ Importado do ESPN! {len(validas)} lutas com fotos. "
                                        f"Palpites antigos zerados."
                                    )
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"Erro ao salvar: {e}")
                                    st.caption(
                                        "Se o erro mencionar 'coluna foto_1 não existe', "
                                        "roda o SQL de migração (veja abaixo) e tenta de novo."
                                    )

        # ===== IMPORT VIA CSV/COLA =====
        with st.expander("📋 Importar card via CSV (cola rápida)", expanded=False):
            st.markdown("""
**Formato aceito** (com ou sem header, com ou sem ID):
```
ID,Lutador_1,Lutador_2,Tipo
1,Belal Muhammad,Gabriel Bonfim,F1
2,Brendan Allen,Edmen Shahbazyan,F2
3,Fares Ziam,Tom Nolan,PRINCIPAL
```

Ou simples (sem header, sem ID):
```
Belal Muhammad, Gabriel Bonfim, F1
Brendan Allen, Edmen Shahbazyan, F2
```

**Tipos válidos:** `F1` (main/title, 2pts), `F2` (co-main), `PRINCIPAL`, `PRELIM` (default).
Separador: vírgula `,` ou ponto-e-vírgula `;`. Se omitir o tipo, vira `PRELIM`.
            """)

            def parse_csv(text):
                """Parser flexível: detecta header, ID opcional, Foto_1/Foto_2 opcionais"""
                linhas = [ln for ln in text.strip().splitlines() if ln.strip()]
                if not linhas:
                    return []
                # Detecta e remove header (se primeira linha tiver 'lutador' ou 'ID' case-insensitive)
                primeira = linhas[0].lower()
                if "lutador" in primeira or primeira.startswith("id,") or primeira.startswith("id;"):
                    linhas = linhas[1:]

                resultado = []
                for ln in linhas:
                    parts = [p.strip() for p in ln.replace(";", ",").split(",") if p.strip() != ""]
                    if len(parts) < 2:
                        continue
                    # Detecta se primeira coluna é ID numérico → descarta
                    if parts[0].isdigit() and len(parts) >= 3:
                        parts = parts[1:]
                    if len(parts) < 2 or not parts[0] or not parts[1]:
                        continue
                    l1, l2 = parts[0], parts[1]
                    tp = (parts[2].upper() if len(parts) > 2 else "PRELIM")
                    if tp not in ("F1","F2","PRINCIPAL","PRELIM"):
                        tp = "PRELIM"
                    foto1 = parts[3] if len(parts) > 3 else ""
                    foto2 = parts[4] if len(parts) > 4 else ""
                    resultado.append({"l1": l1, "l2": l2, "tipo": tp, "foto_1": foto1, "foto_2": foto2})
                return resultado

            csv_text = st.text_area(
                "Cole aqui",
                height=240,
                placeholder="ID,Lutador_1,Lutador_2,Tipo,Foto_1,Foto_2\n1,Lutador A,Lutador B,F1,https://...,https://...\n2,Lutador C,Lutador D,F2\n...",
                key="csv_import",
            )
            st.caption("Colunas Foto_1/Foto_2 são opcionais — sem elas, cai no avatar com iniciais.")
            cb1, cb2 = st.columns(2)
            with cb1:
                if st.button("👁️ Preview"):
                    parsed = parse_csv(csv_text)
                    if parsed:
                        rows_pv = ""
                        for i, p in enumerate(parsed):
                            f_ok = "📷" if (p["foto_1"] or p["foto_2"]) else "—"
                            rows_pv += (
                                f'<tr>'
                                f'<td>{i+1}</td>'
                                f'<td>{p["l1"]}</td>'
                                f'<td>{p["l2"]}</td>'
                                f'<td style="font-weight:600; color:var(--mm-red)">{p["tipo"]}</td>'
                                f'<td>{f_ok}</td>'
                                f'</tr>'
                            )
                        st.markdown(
                            f'<table class="rank-table">'
                            f'<thead><tr><th>#</th><th>LUTADOR 1</th><th>LUTADOR 2</th><th>TIPO</th><th>FOTO</th></tr></thead>'
                            f'<tbody>{rows_pv}</tbody></table>',
                            unsafe_allow_html=True,
                        )
                        st.caption(f"{len(parsed)} lutas detectadas.")
                    else:
                        st.warning("Nada válido pra processar.")
            with cb2:
                if st.button("🚀 IMPORTAR e SALVAR"):
                    parsed = parse_csv(csv_text)
                    validas = [{
                        "id": i+1,
                        "lutador_1": p["l1"],
                        "lutador_2": p["l2"],
                        "tipo": p["tipo"],
                        "ordem": i+1,
                        "foto_1": p["foto_1"],
                        "foto_2": p["foto_2"],
                        "band_1": "", "band_2": "",
                    } for i, p in enumerate(parsed)]
                    if not validas:
                        st.error("Nada válido pra importar.")
                    else:
                        try:
                            sb.table("resultados").delete().neq("luta_id", 0).execute()
                            sb.table("palpites").delete().neq("id", 0).execute()
                            sb.table("lutas").delete().neq("id", 0).execute()
                            sb.table("lutas").insert(validas).execute()
                            sb.table("config").update({
                                "fotn_1":"", "fotn_2":"", "potn_1":"", "potn_2":"",
                            }).eq("id", 1).execute()
                            invalidate_cache()
                            if "card_editor" in st.session_state:
                                del st.session_state.card_editor
                            st.success(f"✅ Importado! {len(validas)} lutas. Palpites antigos zerados.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Erro: {e}")

        st.markdown("---")

        # ----- Resultados das lutas -----
        st.markdown('<div class="admin-section">🏁 Resultados</div>', unsafe_allow_html=True)
        st.caption("Vencedor + pontos da luta (edite os pontos por luta livremente). "
                   "📡 = preenchido pela ESPN; dá pra trocar à mão normalmente.")
        resultados_novos = []
        # luta cujo resultado no banco é o mesmo que a ESPN dá (consulta em cache, sem custo extra)
        espn_ids = set()
        _evid = str(cfg_adm.get("espn_evento") or "").strip()
        if _evid:
            try:
                _cas = casar_espn(lutas_adm, espn_resultados(_evid), f2_flag)
                for _, _r in res_adm.iterrows():
                    _c = _cas.get(int(_r["luta_id"]))
                    if _c and str(_r["vencedor_real"]).strip() == _c[0]:
                        espn_ids.add(int(_r["luta_id"]))
            except Exception:
                pass

        for _, luta in lutas_adm.iterrows():
            lid = int(luta["id"])
            l1, l2 = str(luta["lutador_1"]).strip(), str(luta["lutador_2"]).strip()
            tipo = str(luta["tipo"]).strip().upper()

            venc_atual = "Selecione"
            peso_atual = 2 if tipo == "F1" else (2 if tipo == "F2" and f2_flag else 1)

            mask = res_adm["luta_id"] == lid
            if mask.any():
                v_real = str(res_adm.loc[mask, "vencedor_real"].values[0]).strip()
                if v_real and v_real != "None": venc_atual = v_real
                p_val = res_adm.loc[mask, "pontos"].values[0]
                if pd.notna(p_val):
                    try: peso_atual = int(p_val)
                    except: pass

            opcoes = ["Selecione", l1, l2, "Empate", "Cancelada"]
            if venc_atual not in opcoes: venc_atual = "Selecione"
            idx = opcoes.index(venc_atual)

            # O widget guarda o valor da 1ª vez que apareceu. Se o banco mudou depois
            # (a ESPN gravou, ou outro aparelho salvou), o campo passa a mostrar o novo.
            db_key = f"_res_db_{lid}"
            if st.session_state.get(db_key) != (venc_atual, peso_atual):
                st.session_state[f"res_{lid}"] = venc_atual
                st.session_state[f"peso_{lid}"] = peso_atual
                st.session_state[db_key] = (venc_atual, peso_atual)

            origem = " · 📡 ESPN" if lid in espn_ids else ""
            st.markdown(f"<div style='color:var(--muted); font-size:.8rem; margin-top:.8rem'>Luta {lid} · {l1} vs {l2}{origem}</div>", unsafe_allow_html=True)
            c1, c2 = st.columns([4,1])
            with c1:
                venc = st.selectbox(f"r{lid}", opcoes, key=f"res_{lid}", label_visibility="collapsed")
            with c2:
                peso = st.number_input(f"p{lid}", min_value=1, step=1, key=f"peso_{lid}", label_visibility="collapsed", help="Pts")
            # só vai pro banco o que o admin mudou nesta tela; o resto fica como está
            # (assim um campo desatualizado não apaga um resultado que a ESPN acabou de gravar)
            if (venc, int(peso)) != (venc_atual, int(peso_atual)):
                resultados_novos.append({"luta_id":lid, "vencedor_real":venc, "pontos":int(peso)})

        # ----- Bônus -----
        st.markdown('<div class="admin-section">🌟 Bônus da Noite</div>', unsafe_allow_html=True)
        todos_lut_adm = sorted(set(lutas_adm["lutador_1"].tolist() + lutas_adm["lutador_2"].tolist())) if not lutas_adm.empty else []
        lista_fights_adm = ["— Nenhum —"] + [f"{l['lutador_1']} vs {l['lutador_2']}" for _, l in lutas_adm.iterrows()]

        pf1 = str(cfg_adm.get("fotn_1","")).strip()
        pf2 = str(cfg_adm.get("fotn_2","")).strip()
        pp1 = str(cfg_adm.get("potn_1","")).strip()

        fotn_idx = 0
        if pf1 and pf2:
            op = f"{pf1} vs {pf2}"
            op_rev = f"{pf2} vs {pf1}"
            if op in lista_fights_adm: fotn_idx = lista_fights_adm.index(op)
            elif op_rev in lista_fights_adm: fotn_idx = lista_fights_adm.index(op_rev)

        default_potn = [p.strip() for p in pp1.split(",")] if pp1 else []
        default_potn = [p for p in default_potn if p in todos_lut_adm]

        cf, cp = st.columns(2)
        with cf:
            st.markdown("**🌟 Luta da Noite**")
            fotn_adm = st.selectbox("FOTN_adm", lista_fights_adm, index=fotn_idx,
                                    key="adm_fotn", label_visibility="collapsed")
        with cp:
            st.markdown("**⚡ Performance (múltiplos)**")
            potn_list = st.multiselect("POTN_adm", todos_lut_adm, default=default_potn,
                                       key="adm_potn", label_visibility="collapsed")

        if fotn_adm != "— Nenhum —":
            fotn_1v, fotn_2v = fotn_adm.split(" vs ")
        else:
            fotn_1v, fotn_2v = "", ""
        potn_1v = ", ".join(potn_list)

        st.markdown("---")
        if st.button("💾 SALVAR TUDO"):
            try:
                # Salva só os resultados alterados nesta tela (upsert)
                if resultados_novos:
                    sb.table("resultados").upsert(resultados_novos).execute()
                # Salva config
                sb.table("config").update({
                    "fotn_1": fotn_1v, "fotn_2": fotn_2v,
                    "potn_1": potn_1v, "potn_2": "",
                    "f2_especial": bool(f2_flag),
                    "bloqueado": bool(bloq_flag),
                    "abertura": abertura_in.strip(),
                    "fechamento": fechamento_in.strip(),
                }).eq("id", 1).execute()
                invalidate_cache()
                st.success("🏆 Tudo salvo!")
            except Exception as e:
                st.error(f"Erro: {e}")

        # ----- Ranking em imagem (pro grupo) -----
        st.markdown("---")
        st.markdown('<div class="admin-section">📸 Ranking em imagem</div>', unsafe_allow_html=True)
        rk_img = calcular_ranking(load_palpites(), lutas_adm, res_adm, cfg_adm)
        if rk_img.empty:
            st.caption("A imagem fica disponível depois do primeiro resultado.")
        else:
            # padrão: dourado em evento numerado (temas de cinturão), preto no resto
            numerado = str(cfg_adm.get("tema") or "") in ("ouro", "cinturao", "numbered", "especial")
            ci1, ci2 = st.columns(2)
            with ci1:
                estilo_lbl = st.radio("Modelo", ["🏆 Dourado · numerado", "🖤 Preto · Fight Night"],
                                      index=0 if numerado else 1, key="img_estilo")
            v_res = res_adm["vencedor_real"].astype(str).str.strip().str.upper() if not res_adm.empty else pd.Series([], dtype=str)
            n_apur = int((~v_res.isin(["", "SELECIONE", "NONE", "NAN"])).sum())
            n_lutas = len(lutas_adm)
            with ci2:
                img_tit = st.text_input("Título", key="img_titulo",
                                        value="RANKING FINAL" if n_apur >= n_lutas else "RANKING PARCIAL")
            principal = lutas_adm.sort_values("ordem").iloc[0] if not lutas_adm.empty else None
            sobren = lambda n: str(n).split()[-1] if str(n).split() else str(n)
            ev_pad = (f"UFC · {sobren(principal['lutador_1'])} vs {sobren(principal['lutador_2'])}"
                      if principal is not None else "UFC")
            img_ev = st.text_input("Evento (linha abaixo do título)", value=ev_pad, key="img_evento")
            if st.button("🎨 GERAR IMAGEM", key="img_gerar"):
                linhas_img = [{"pos": int(r["Pos"]), "nome": str(r["Nome"]), "pts": int(r["Pontos"]),
                               "acertos": int(r["Acertos"]), "bonus": int(r.get("Bonus", 0) or 0)}
                              for _, r in rk_img.iterrows()]
                detalhe = (f"{n_lutas} lutas · {len(linhas_img)} participantes" if n_apur >= n_lutas
                           else f"{n_apur} de {n_lutas} lutas apuradas · {len(linhas_img)} participantes")
                with st.spinner("Desenhando…"):
                    st.session_state["_img_rank"] = gerar_imagem_ranking(
                        linhas_img, "dourado" if estilo_lbl.startswith("🏆") else "preto",
                        img_tit or "RANKING FINAL", img_ev, detalhe, _baixar_fontes(),
                        rotulo="CAMPEÃO DA NOITE" if n_apur >= n_lutas else "LIDERANDO")
                c1_ = linhas_img[0]
                st.session_state["_img_legenda"] = (
                    f"🏆 {(img_tit or 'RANKING FINAL').title()} · Bolão UVR\n"
                    f"{'🥇 Campeão' if n_apur >= n_lutas else '🔝 Liderando'}: {c1_['nome']} ({c1_['pts']} pts)")
            if st.session_state.get("_img_rank"):
                img_b = st.session_state["_img_rank"]
                nome_arq = f"ranking_uvr_{datetime.now().strftime('%d-%m-%Y')}.jpg"
                st.image(img_b, width="stretch")
                botao_whatsapp(img_b, nome_arq, st.session_state.get("_img_legenda", ""))
                st.download_button("⬇️ BAIXAR IMAGEM", img_b, file_name=nome_arq,
                                   mime="image/jpeg", key="img_baixar")
                st.caption("📲 abre o compartilhar do celular com a imagem pronta: toque no WhatsApp "
                           "e escolha o grupo. No computador, ele baixa a imagem e abre o WhatsApp.")

        # ----- Reset -----
        st.markdown("---")
        st.markdown('<div class="admin-section" style="color:#E50914">🚨 Zona de Perigo</div>', unsafe_allow_html=True)
        st.warning("Apaga TODOS os palpites e resultados (mantém o card de lutas).")
        senha_reset = st.text_input("Senha admin para confirmar", type="password", key="reset_pw")
        if st.button("🧨 ZERAR BOLÃO"):
            if senha_reset == SENHA:
                try:
                    sb.table("palpites").delete().neq("id", 0).execute()
                    sb.table("resultados").delete().neq("luta_id", 0).execute()
                    sb.table("config").update({
                        "fotn_1":"", "fotn_2":"", "potn_1":"", "potn_2":"",
                        "bloqueado": False, "abertura":"", "fechamento":"",
                    }).eq("id", 1).execute()
                    invalidate_cache()
                    st.success("💥 Resetado!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Erro: {e}")
            else:
                st.error("Senha incorreta.")

        st.markdown("---")
        if st.button("🚪 SAIR"):
            st.session_state.admin_ok = False
            st.rerun()
