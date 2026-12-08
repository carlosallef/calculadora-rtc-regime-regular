"""Manda as MESMAS operações sintéticas à versão em produção e à nova e resume toda diferença.
Uso: comparar.py URL_ANTERIOR DB_ANTERIOR URL_NOVA DB_NOVA. Só dado público da Receita."""
import collections, json, sqlite3, sys, time, urllib.error, urllib.request as u
from decimal import Decimal as D

UA, DA, UB, DB = sys.argv[1:]
da, db = (sqlite3.connect(f"file:{x}?mode=ro", uri=True) for x in (DA, DB))
NOM = {"cbs": 8.8, "ibsEstadual": 0.05, "ibsMunicipal": 0.05}
tempo = collections.Counter(); n_req = 0

def http(base, rota, corpo=None):
    global n_req
    n_req += 1; t = time.time()
    q = u.Request(base + rota, None if corpo is None else json.dumps(corpo).encode(),
                  {"Content-Type": "application/json"})
    try:
        with u.urlopen(q, timeout=120) as r: s, d = r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        b = e.read()
        try: d = json.loads(b)
        except ValueError: d = b.decode("utf-8", "replace")[:200]
        if isinstance(d, dict): d = {k: v for k, v in d.items() if k not in ("timestamp", "instance", "type")}
        s = e.code
    tempo[base] += time.time() - t
    return s, d

def op(dia, itens, tp=None):
    o = {"id": "cmp", "versao": "1.0.0", "dhFatoGerador": dia + "T12:00:00-03:00", "municipio": 3304557,
         "uf": "RJ", "itens": [{"numero": i, "quantidade": 2, "unidade": "UN", **x} for i, x in enumerate(itens, 1)]}
    if tp: o["tpDoc"] = tp
    if dia >= "2027": [i.update(aliquotasNominais=NOM) for i in o["itens"]]
    return o

def folhas(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if k != "memoriaCalculo": yield from folhas(v, f"{p}.{k}" if p else k)
    elif isinstance(o, list):
        for i, v in enumerate(o): yield from folhas(v, f"{p}[{i}]")
    else: yield p, o

dif = collections.defaultdict(lambda: [0, []])
def anota(tema, campo, ctx, a, b):
    d = dif[(tema, campo)]; d[0] += 1
    if len(d[1]) < 6: d[1].append((ctx, a, b))

def compara_op(tema, o):
    (sa, ra), (sb, rb) = http(UA, "/observabilidade/regime-geral", o), http(UB, "/observabilidade/regime-geral", o)
    if sa != sb or sa != 200: anota(tema, "HTTP", o["itens"][0], (sa, str(ra)[:200]), (sb, str(rb)[:200])); return
    for it, x, y in zip(o["itens"], ra["objetos"], rb["objetos"]):
        ctx = (o["dhFatoGerador"][:10], o.get("tpDoc"), it["cClassTrib"], it.get("ncm") or it.get("nbs"), str(it["baseCalculo"]))
        ea, eb = (tuple([z["estadoItem"]] + [e.get("code") for e in z.get("erros") or []]) for z in (x, y))
        if ea != eb: anota(tema, "estado", ctx, ea, eb); continue
        fa, fb = dict(folhas(x.get("tribCalc") or {})), dict(folhas(y.get("tribCalc") or {}))
        for k in sorted(set(fa) | set(fb)):
            if fa.get(k) != fb.get(k): anota(tema, k, ctx, fa.get(k), fb.get(k))
        g = ((y.get("tribCalc") or {}).get("IBSCBS") or {}).get("gIBSCBS") or {}
        if g and "gIBSUF" in g and D(g["vIBS"]) != D(g["gIBSUF"]["vIBSUF"]) + D(g["gIBSMun"]["vIBSMun"]):
            anota("INVARIANTE nova", "vIBS≠UF+Mun", ctx, g["vIBS"], "")
    fa, fb = dict(folhas(ra.get("total") or {})), dict(folhas(rb.get("total") or {}))
    for k in sorted(set(fa) | set(fb)):
        if fa.get(k) != fb.get(k): anota(tema, "total:" + k.split("tribCalc.")[-1], (o["dhFatoGerador"][:10], len(o["itens"])), fa.get(k), fb.get(k))
    soma = sum(D(((y.get("tribCalc") or {}).get("IBSCBS") or {}).get("gIBSCBS", {}).get("gCBS", {}).get("vCBS", "0")) for y in rb["objetos"])
    tot = D((((rb.get("total") or {}).get("tribCalc") or {}).get("IBSCBSTot") or {}).get("gCBS", {}).get("vCBS", "0"))
    if soma != tot: anota("INVARIANTE nova", "total vCBS≠soma", "", str(tot), str(soma))

def lotes(x, n=100):
    for i in range(0, len(x), n): yield x[i:i + n]

SQL = """SELECT DISTINCT c.CLTR_CD, c.CLTR_NOMENCLATURA, t.TPDF_TIPO, c.CLTR_ID FROM CLASSIFICACAO_TRIBUTARIA c
 JOIN TRIBUTO_SITUACAO_TRIBUTARIA s ON s.TRST_SITR_ID = c.CLTR_SITR_ID AND s.TRST_TBTO_ID = 2
 JOIN TIPO_DFE_CLASSIFICACAO d ON d.TDCL_CLTR_ID = c.CLTR_ID JOIN TIPO_DFE t ON t.TPDF_ID = d.TDCL_TPDF_ID
 WHERE t.TPDF_TIPO IN (55, 65, 91)"""
codigos = {}
for base in (da, db):
    for cd, nom, tp, cid in base.execute(SQL): codigos.setdefault(cd, [nom, set(), cid])[1].add(tp)
ncms = sorted({r[0] for base in (da, db) for r in base.execute("SELECT NCM_CD FROM NCM WHERE length(NCM_CD) = 8")})
nbss = sorted({r[0] for base in (da, db) for r in base.execute("SELECT NBS_CD FROM NBS WHERE length(NBS_CD) = 9")})
print(len(codigos), "cClassTrib;", len(ncms), "NCM;", len(nbss), "NBS")

def produto(cd, nom, cid):
    for (n,) in db.execute("SELECT NCMA_NCM_CD FROM NCM_APLICAVEL WHERE NCMA_CLTR_ID = ?", (cid,)):
        x = next((k for k in ncms if k.startswith(n)), None)
        if x: return {"ncm": x}
    for (n,) in db.execute("SELECT NBSA_NBS_CD FROM NBS_APLICAVEL WHERE NBSA_CLTR_ID = ?", (cid,)):
        x = next((k for k in nbss if k.startswith(n)), None)
        if x: return {"nbs": x}
    return {"nbs": "122011200"} if nom == "NBS" else {"ncm": "19021100"}

BASES = ["0.01", "12.00", "14.00", "25.00", "33.33", "55.55", "690.52", "1234.56", "2315.79", "999999.99"]
for dia in ("2026-11-15", "2026-12-08", "2027-03-10"):
    for b in BASES:                                  # cada classificação, cada base
        its = [{"cst": c[:3], "cClassTrib": c, "baseCalculo": b, **produto(c, v[0], v[2])} for c, v in sorted(codigos.items())]
        for l in lotes(its, 60): compara_op("cClassTrib × base", op(dia, l))
    for tp in (55, 65):                              # o vínculo com o documento
        its = [{"cst": c[:3], "cClassTrib": c, "baseCalculo": "100.00", **produto(c, v[0], v[2])} for c, v in sorted(codigos.items())]
        for l in lotes(its, 60): compara_op(f"tpDoc {tp}", op(dia, l, tp))
    its = [{"cst": c[:3], "cClassTrib": c, "baseCalculo": "100.00", "nbs": "122011200"} for c, v in sorted(codigos.items()) if 91 in v[1]]
    for l in lotes(its, 60): compara_op("serviço com NBS", op(dia, l))
for tp in (55, 65):
    for z in ("00", "00000000"): compara_op(f"NCM zerado tpDoc {tp}", op("2026-12-08", [{"cst": "000", "cClassTrib": "000001", "ncm": z, "baseCalculo": "100.00"}], tp))
for k in range(1, 400):                              # totais com muitos itens
    compara_op("totais", op("2026-12-08", [{"cst": "000", "cClassTrib": "000001", "ncm": "19021100", "baseCalculo": f"{(k * 37 + j * 91) % 9000 + 0.05 * j:.2f}"} for j in range(1, 6)], 55))
for l in lotes(ncms): compara_op("todo NCM com 000001", op("2026-12-08", [{"cst": "000", "cClassTrib": "000001", "ncm": n, "baseCalculo": "100.00"} for n in l], 55))
for c, v in sorted(codigos.items()):                 # anexo × NCM: a regra do REG-011
    pre = {r[0][:4] for base in (da, db) for r in base.execute("SELECT NCMA_NCM_CD FROM NCM_APLICAVEL WHERE NCMA_CLTR_ID = ?", (v[2],))}
    alvo = [n for n in ncms if n[:4] in pre]
    for l in lotes(alvo): compara_op("anexo × NCM", op("2026-12-08", [{"cst": c[:3], "cClassTrib": c, "ncm": n, "baseCalculo": "100.00"} for n in l], 55))
for dia in ("2026-11-15", "2026-12-06", "2026-12-07", "2027-01-05"):
    for n in nbss:
        a, b = (http(x, f"/nfse/situacoes-classificacoes-tributarias?nbs={n}&data={dia}") for x in (UA, UB))
        f = lambda r: (r[0], sorted(p.get("codigoClassificacaoTributaria") for p in r[1]) if isinstance(r[1], list) else str(r[1])[:120])
        if f(a) != f(b): anota("pares do NBS", dia, n, f(a), f(b))
for rota in ("/dados-abertos/aliquota-uniao?data=2026-12-08", "/dados-abertos/aliquota-uf?codigoUf=33&data=2026-12-08",
             "/dados-abertos/aliquota-municipio?codigoMunicipio=3304557&data=2026-12-08", "/dados-abertos/aliquota-uniao?data=2027-01-05",
             "/nfse/indicador-operacao?dataOcorrenciaFatoGerador=2026-11-15", "/nfse/indicador-operacao?dataOcorrenciaFatoGerador=2026-12-08"):
    a, b = http(UA, rota), http(UB, rota)
    print("ROTA", rota, "igual" if a == b else f"DIFERE\n   ant {str(a)[:500]}\n   nova {str(b)[:500]}")
corpo = {"anoFatoGerador": 2027, "tipoDocumento": 55, "natureza": "bem", "vProd": 1000.005, "vFrete": 50.0, "vDesc": 50.0, "vIS": 30.0, "vPIS": 9.25}
print("BASE ant ", http(UA, "/base-calculo/base-calculo-unificada", corpo)); print("BASE nova", http(UB, "/base-calculo/base-calculo-unificada", corpo))
print(f"\n{n_req} pedidos; segundos por versão: ant {tempo[UA]:.0f}, nova {tempo[UB]:.0f}\n")
for (t, c), (n, ex) in sorted(dif.items()):
    print(f"[{t}] {c}: {n}")
    for e in ex: print("     ", e)
