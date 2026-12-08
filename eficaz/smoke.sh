#!/usr/bin/env bash
# Sobe a imagem como a produção sobe (só-leitura, /tmp com exec, 1 GB, -Xmx640m) e confere:
# health, versão, commit no label, alíquotas de dezembro/2026 e os arredondamentos da 1.7.2.
# Deixa o container `rtc` no ar (porta 18080 do runner) para o passo seguinte.
set -euo pipefail
img="$1"; : "${VERSAO:?}" "${VERSAO_DB:?}" "${COMMIT:?}"
subir() { # nome, args extras
  local nome="$1"; shift
  docker run -d --name "$nome" --memory 1g --read-only --tmpfs /tmp:rw,exec,nosuid,size=128m \
    --security-opt no-new-privileges:true -e JAVA_OPTS="-Xmx640m -XX:+ExitOnOutOfMemoryError" "$@" "$img" >/dev/null
  local t0=$SECONDS
  until docker exec "$nome" curl -fsS http://localhost:9101/health >/dev/null 2>&1; do
    [ "$(docker inspect -f '{{.State.Running}}' "$nome")" = true ] || { docker logs "$nome"; exit 1; }
    [ $((SECONDS-t0)) -lt 240 ] || { docker logs "$nome" | tail -60; exit 1; }
    sleep 1
  done
  echo "$nome: health UP em $((SECONDS-t0)) s"
}
docker run --rm --entrypoint java "$img" -XX:-UseBASE64Intrinsics -version
test "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$img")" = "$COMMIT"
# Sem rede nenhuma: o cálculo não pode depender da internet.
subir rtc-sem-rede --network none
docker exec rtc-sem-rede curl -fsS http://localhost:8080/api/calculadora/dados-abertos/versao; echo
docker rm -f rtc-sem-rede >/dev/null
subir rtc -p 127.0.0.1:18080:8080
docker logs rtc 2>&1 | tail -15
python3 - <<'PY'
import json, os, urllib.request as u
B = "http://127.0.0.1:18080/api/calculadora"
def get(r): return json.load(u.urlopen(B + r, timeout=30))
def calc(op):
    q = u.Request(B + "/observabilidade/regime-geral", json.dumps(op).encode(), {"Content-Type": "application/json"})
    return json.load(u.urlopen(q, timeout=30))
v = get("/dados-abertos/versao"); print(v)
assert (v["versaoApp"], v["versaoDb"]) == (os.environ["VERSAO"], os.environ["VERSAO_DB"])
def op(dia, bases, nom=None):
    it = [{"numero": n, "ncm": "19021100", "cst": "000", "cClassTrib": "000001", "baseCalculo": b,
           "quantidade": 1, "unidade": "UN", **({"aliquotasNominais": nom} if nom else {})}
          for n, b in enumerate(bases, 1)]
    return {"id": "smoke", "versao": "1.0.0", "dhFatoGerador": dia + "T12:00:00-03:00",
            "municipio": 3304557, "uf": "RJ", "tpDoc": 55, "itens": it}
for dia in ("2026-11-15", "2026-12-08", "2026-12-31"):
    r = calc(op(dia, [14, 14])); g = [o["tribCalc"]["IBSCBS"]["gIBSCBS"] for o in r["objetos"]]
    assert {o["estadoItem"] for o in r["objetos"]} == {"CALCULADO"}
    assert (g[0]["gCBS"]["pCBS"], g[0]["gIBSUF"]["pIBSUF"], g[0]["gIBSMun"]["pIBSMun"]) == ("0.90", "0.10", "0.00"), g
    assert [x["gCBS"]["vCBS"] for x in g] == ["0.13", "0.13"]
    assert r["total"]["tribCalc"]["IBSCBSTot"]["gCBS"]["vCBS"] == "0.26", r["total"]
r = calc(op("2027-03-10", [12], {"cbs": 8.8, "ibsEstadual": 0.05, "ibsMunicipal": 0.05}))
g = r["objetos"][0]["tribCalc"]["IBSCBS"]["gIBSCBS"]
assert (g["gIBSUF"]["vIBSUF"], g["gIBSMun"]["vIBSMun"], g["vIBS"]) == ("0.01", "0.01", "0.02"), g
print("2027:", r["objetos"][0]["estadoItem"]); print("smoke OK")
PY
docker stats --no-stream rtc
