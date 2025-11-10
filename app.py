# app.py
import os
import json
from flask import Flask, request, render_template, jsonify
import pulp
import google.generativeai as genai

app = Flask(__name__)

# Opcional: modo Texto Natural com Gemini (se tiver a chave)
GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY")
if GOOGLE_API_KEY:
    genai.configure(api_key=GOOGLE_API_KEY)

# =========================
# Utilidades simples
# =========================
def _fmt_num(x):
    if x is None:
        return ""
    try:
        x = float(x)
    except Exception:
        return str(x)
    return str(int(round(x))) if abs(x - round(x)) < 1e-6 else f"{x:g}"

def _uso(expr: dict, vars_list, sol: dict) -> float:
    total = 0.0
    for v in vars_list:
        total += float(expr.get(v, 0)) * float(sol.get(v, 0))
    return total

# =========================
# Explicações (SEM heurística)
# =========================
def explanation_ultra_simple(problem: dict, result: dict) -> str:
    """
    Texto claro, sem jargão e SEM heurísticas.
    Finaliza SEMPRE com o bloco 'Solução final'.
    """
    sense      = (problem or {}).get("sense", "max")
    variables  = (problem or {}).get("variables", []) or []
    objective  = (problem or {}).get("objective", {}) or {}
    cons       = (problem or {}).get("constraints", []) or []
    sol        = (result  or {}).get("solution", {}) or {}
    obj_val    = (result  or {}).get("objective_value", None)

    if not variables:
        return "Solução encontrada."

    # 1) Introdução
    meta = "ganhar o maior lucro possível" if sense == "max" else "gastar o mínimo possível"
    if len(variables) == 1:
        intro = f"A empresa quer descobrir quanto produzir de {variables[0]} por semana para {meta}, sem ultrapassar os limites."
    elif len(variables) == 2:
        intro = f"A empresa quer descobrir quanto produzir de {variables[0]} e de {variables[1]} por semana para {meta}, sem ultrapassar os limites."
    else:
        lista = ", ".join(variables[:-1]) + f" e {variables[-1]}"
        intro = f"A empresa quer descobrir quanto produzir de {lista} por semana para {meta}, sem ultrapassar os limites."

    linhas = [intro, ""]

    # 2) Limites
    if cons:
        linhas.append("Limites por semana:")
        for i, c in enumerate(cons, start=1):
            rhs = _fmt_num(c.get("rhs", 0))
            linhas.append(f"• Recurso {i}: {rhs}")
        linhas.append("")

    # 3) Sabendo que (consumo por variável)
    if cons:
        linhas.append("Sabendo que cada item usa:")
        for v in variables:
            usos = []
            for i, c in enumerate(cons, start=1):
                coef = c.get("expr", {}).get(v, 0)
                if coef:
                    usos.append(f"{_fmt_num(coef)} do Recurso {i}")
            if usos:
                usos_txt = usos[0] if len(usos) == 1 else ", ".join(usos[:-1]) + f" e {usos[-1]}"
                linhas.append(f"• 1 unidade de {v} usa {usos_txt}.")
        linhas.append("")

    # 4) Conferência rápida
    if cons and sol:
        linhas.append("Conferindo os limites (uso vs. limite):")
        for i, c in enumerate(cons, start=1):
            usado = _uso(c.get("expr", {}), variables, sol)
            rhs   = float(c.get("rhs", 0))
            op    = c.get("op", "<=")
            if op == "<=":
                sobra = rhs - usado
                linhas.append(f"• Recurso {i}: pode até {_fmt_num(rhs)}; usou {_fmt_num(usado)}; sobrou {_fmt_num(sobra)}.")
            elif op == ">=":
                falta = usado - rhs
                linhas.append(f"• Recurso {i}: precisa de pelo menos {_fmt_num(rhs)}; usou {_fmt_num(usado)}; diferença {_fmt_num(falta)}.")
            else:
                diff = abs(usado - rhs)
                linhas.append(f"• Recurso {i}: deve ser igual a {_fmt_num(rhs)}; usou {_fmt_num(usado)}; diferença {_fmt_num(diff)}.")
        linhas.append("")

    # 5) SOLUÇÃO FINAL (sempre por último)
    linhas.append("Solução final:")
    if sol:
        partes = [f"{_fmt_num(sol.get(v, 0))} de {v}" for v in variables]
        prod_txt = partes[0] if len(partes) == 1 else (", ".join(partes[:-1]) + f" e {partes[-1]}")
        linhas.append(f"• Produzir: {prod_txt}.")
    if obj_val is not None:
        meta_pal = "lucro" if sense == "max" else "custo"
        linhas.append(f"• Resultado ({meta_pal}): {_fmt_num(obj_val)}.")

    return "\n".join(linhas).strip()

def explanation_tech(problem: dict, result: dict) -> str:
    """Resumo técnico simples (para o painel 'Detalhes técnicos' do front)."""
    sense     = (problem or {}).get("sense", "max")
    variables = (problem or {}).get("variables", []) or []
    obj       = (problem or {}).get("objective", {}) or {}
    cons      = (problem or {}).get("constraints", []) or []
    sol       = (result  or {}).get("solution", {}) or {}
    obj_val   = (result  or {}).get("objective_value", None)

    goal = "maximizar" if sense == "max" else "minimizar"
    obj_terms = [f"{obj.get(v,0):g}×{v}" for v in variables if obj.get(v,0) != 0]
    obj_str = " + ".join(obj_terms) if obj_terms else "(sem coeficientes)"

    linhas = [f"Objetivo: {goal} {obj_str}."]
    if sol:
        partes = [f"{_fmt_num(sol.get(v,0))} de {v}" for v in variables]
        sol_txt = partes[0] if len(partes) == 1 else (", ".join(partes[:-1]) + f" e {partes[-1]}")
        linhas.append(f"Solução: {sol_txt}.")
    if obj_val is not None:
        linhas.append(f"Valor objetivo: {_fmt_num(obj_val)}.")

    if cons:
        linhas.append("Limites verificados:")
        for i, c in enumerate(cons, start=1):
            left = _uso(c.get("expr", {}), variables, sol)
            rhs = float(c.get("rhs", 0))
            op = c.get("op", "<=")
            if op == "<=":
                slack = rhs - left
            elif op == ">=":
                slack = left - rhs
            else:
                slack = abs(left - rhs)
            linhas.append(f"• Recurso {i}: uso {_fmt_num(left)} / limite {_fmt_num(rhs)} → sobra {_fmt_num(slack)}.")
    return "\n".join(linhas)

# =========================
# Solver LP
# =========================
def solve_lp(problem: dict) -> dict:
    sense = problem.get("sense", "max")
    vars_names = problem.get("variables", []) or []
    obj = problem.get("objective", {}) or {}
    constraints = problem.get("constraints", []) or []
    var_bounds = problem.get("var_bounds", {}) or {}

    prob = pulp.LpProblem("PL_chat", pulp.LpMaximize if sense == "max" else pulp.LpMinimize)
    lp_vars = {}
    for v in vars_names:
        lb, ub = 0, None
        if v in var_bounds:
            b = var_bounds[v]
            lb = b[0] if b and b[0] is not None else 0
            ub = b[1] if b and len(b) > 1 else None
        lp_vars[v] = pulp.LpVariable(v, lowBound=lb, upBound=ub)

    prob += pulp.lpSum([obj.get(v, 0) * lp_vars[v] for v in vars_names])

    for i, c in enumerate(constraints):
        expr = c.get("expr", {}) or {}
        op = c.get("op", "<=")
        rhs = float(c.get("rhs", 0))
        left = pulp.lpSum([expr.get(v, 0) * lp_vars[v] for v in vars_names])
        if op == "<=":
            prob += (left <= rhs), f"c_{i}"
        elif op == ">=":
            prob += (left >= rhs), f"c_{i}"
        elif op in ("=", "=="):
            prob += (left == rhs), f"c_{i}"
        else:
            return {"error": f"Operador inválido: {op}"}

    solver = pulp.PULP_CBC_CMD(msg=False)
    prob.solve(solver)
    status = pulp.LpStatus[prob.status]
    solution = {v: float(lp_vars[v].value()) for v in vars_names}
    objective_value = float(pulp.value(prob.objective)) if prob.status == 1 else None

    base = {
        "status": status,
        "objective_value": objective_value,
        "solution": solution,
    }

    # extras se o solver prover
    slacks, shadow_prices = {}, {}
    try:
        for name, c in prob.constraints.items():
            try: slacks[name] = float(c.slack)
            except Exception: pass
            try: shadow_prices[name] = float(c.pi)
            except Exception: pass
    except Exception:
        pass
    if slacks: base["slacks"] = slacks
    if shadow_prices: base["shadow_prices"] = shadow_prices
    return base

# =========================
# Parser NL (opcional via Gemini)
# =========================
def parse_nl_with_gemini(text: str) -> dict:
    if not GOOGLE_API_KEY:
        raise RuntimeError("GOOGLE_API_KEY não configurada.")

    prompt = f"""
Converta a descrição abaixo de um problema de Programação Linear em JSON.
Retorne **apenas JSON puro**, sem explicações adicionais, com as chaves:
- sense ("max" ou "min")
- variables (lista)
- objective (mapa)
- constraints (lista de {{expr, op, rhs}})
- var_bounds (opcional)
Texto:
{text}
"""
    model = genai.GenerativeModel("gemini-2.5-flash")
    resp = model.generate_content(prompt)
    text_out = (resp.text or "").strip()

    # tentar extrair JSON
    try:
        i, j = text_out.find("{"), text_out.rfind("}")
        json_part = text_out[i:j+1]
        return json.loads(json_part)
    except Exception as e:
        raise ValueError(f"Erro ao processar JSON retornado pelo Gemini: {text_out}") from e


# =========================
# Rotas
# =========================
@app.route("/")
def index():
    return render_template("index.html", google_enabled=bool(GOOGLE_API_KEY))

@app.route("/solve", methods=["POST"])
def solve_endpoint():
    data = request.get_json()
    mode = data.get("mode", "structured")
    try:
        if mode == "nl":
            nl_text = data.get("text", "") or ""
            problem = parse_nl_with_gemini(nl_text)
        else:
            problem = data.get("problem")
            if problem is None:
                return jsonify({"error": "Nenhum problema estruturado enviado."}), 400

        result = solve_lp(problem)
        # >>> Texto humano + técnico
        result["explanation_simple"] = explanation_ultra_simple(problem, result)
        result["explanation"] = explanation_tech(problem, result)

        return jsonify({"problem": problem, "result": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)