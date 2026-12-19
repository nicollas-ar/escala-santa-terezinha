"""Escalas e avisos — Paróquia Santa Terezinha do Menino Jesus."""
import json
import os
import random
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import database

try:
    FUSO = ZoneInfo("America/Sao_Paulo")
except Exception:
    FUSO = timezone(timedelta(hours=-3))

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("PRODUCAO")),
    MAX_CONTENT_LENGTH=1024 * 1024,
)
chave = os.environ.get("SECRET_KEY")
if os.environ.get("PRODUCAO") and (not chave or len(chave) < 32):
    raise RuntimeError("Defina SECRET_KEY com pelo menos 32 caracteres na produção")
app.secret_key = chave or secrets.token_hex(32)
database.init_db()

DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
        "sexta-feira", "sábado", "domingo")
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro")

GRUPOS_SERVIDORES = {
    "coroinhas": "Coroinhas",
    "acolitos": "Acólitos",
    "cerimoniarios": "Cerimoniários",
    "altar": "Altar geral",
}
GRUPOS = {**GRUPOS_SERVIDORES, "leitor": "Ministros"}
# Ordem do altar: subir nela é promoção; descer é rebaixamento.
ESCADA_ALTAR = {"coroinhas": 1, "acolitos": 2, "cerimoniarios": 3}

def agora():
    return datetime.now(FUSO)

def hoje_iso():
    return agora().date().isoformat()

@app.template_filter("data_bonita")
def data_bonita(valor):
    d = date.fromisoformat(valor)
    return f"{DIAS[d.weekday()]}, {d.day} de {MESES[d.month-1]} de {d.year}"

@app.template_filter("data_curta")
def data_curta(valor):
    return date.fromisoformat(valor).strftime("%d/%m/%Y")

@app.template_filter("hora_bonita")
def hora_bonita(valor):
    return valor.replace(":", "h", 1)

def get_db():
    if "db" not in g:
        g.db = database.conectar()
    return g.db

@app.teardown_appcontext
def close_db(exception):
    c = g.pop("db", None)
    if c is not None:
        c.close()

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]

app.jinja_env.globals["csrf_token"] = csrf_token

@app.before_request
def carregar_usuario():
    g.usuario = None
    ident = session.get("usuario_id")
    if ident:
        g.usuario = get_db().execute(
            "SELECT id,nome,usuario,perfil,ativo,grupo FROM usuarios WHERE id=?", (ident,)
        ).fetchone()
        if not g.usuario or not g.usuario["ativo"]:
            session.clear()
            g.usuario = None
    if request.method == "POST":
        esperado = session.get("csrf", "")
        recebido = request.form.get("csrf_token", "")
        if not esperado or not secrets.compare_digest(esperado, recebido):
            abort(400)

@app.context_processor
def globais():
    return {"usuario_logado": g.get("usuario"), "hoje": hoje_iso(), "grupos": GRUPOS}

@app.after_request
def seguranca(resposta):
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    resposta.headers["X-Frame-Options"] = "DENY"
    resposta.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resposta.headers["Cache-Control"] = "no-store"
    return resposta

def acesso(*perfis):
    def decorador(func):
        @wraps(func)
        def interno(*args, **kwargs):
            if not g.usuario:
                flash("Faça login para continuar.", "erro")
                return redirect(url_for("entrar"))
            if perfis and g.usuario["perfil"] not in perfis:
                abort(403)
            return func(*args, **kwargs)
        return interno
    return decorador

def escalas_para(missas):
    ids = [m["id"] for m in missas]
    if not ids:
        return {}
    marcas = ",".join("?" for _ in ids)
    rows = get_db().execute(
        f"""SELECT e.id,e.missa_id,e.servidor_id,e.funcao,e.ordem,u.nome
            FROM escala e JOIN usuarios u ON u.id=e.servidor_id
            WHERE e.missa_id IN ({marcas})
            ORDER BY e.missa_id,e.ordem,e.id""", ids
    ).fetchall()
    saida = {mid: [] for mid in ids}
    for r in rows:
        saida[r["missa_id"]].append(r)
    return saida

def grupo_atual():
    return g.usuario["grupo"] if g.usuario and g.usuario["perfil"] == "coordenador" else None

def grupos_permitidos():
    """Equipes que o usuário logado administra.

    O padre administra todas. O coordenador do Altar geral comanda o altar
    inteiro: Altar geral, Coroinhas, Acólitos e Cerimoniários. Os demais
    coordenadores administram somente a própria equipe.
    """
    if not g.usuario:
        return {}
    if g.usuario["perfil"] == "padre":
        return dict(GRUPOS)
    grupo = g.usuario["grupo"]
    if grupo == "altar":
        return dict(GRUPOS_SERVIDORES)
    return {grupo: GRUPOS.get(grupo, grupo)}

def filtro_grupos():
    """Trecho SQL que limita a consulta às equipes do usuário logado."""
    if g.usuario and g.usuario["perfil"] == "padre":
        return "", ()
    equipes = tuple(grupos_permitidos())
    return f" AND grupo IN ({','.join('?' for _ in equipes)})", equipes

def conferir_grupo(item):
    if not item or item["grupo"] not in grupos_permitidos():
        abort(404)
    return item

def grupo_selecionado(valor):
    if valor not in GRUPOS:
        abort(400)
    return valor

def grupo_para_criar(valor):
    """Equipe em que uma nova celebração ou aviso será criado."""
    equipes = grupos_permitidos()
    if len(equipes) == 1:
        return next(iter(equipes))
    valor = valor or grupo_atual() or "altar"
    if valor not in equipes:
        abort(400)
    return valor

def avisos(grupo=None):
    if grupo:
        return get_db().execute("SELECT * FROM avisos WHERE grupo=? ORDER BY id DESC", (grupo,)).fetchall()
    filtro, parametros = filtro_grupos()
    return get_db().execute("SELECT * FROM avisos WHERE 1=1" + filtro + " ORDER BY id DESC", parametros).fetchall()

def pode_mudar_equipe():
    """Só o padre e o coordenador do Altar geral promovem ou rebaixam servidores."""
    if not g.usuario:
        return False
    return g.usuario["perfil"] == "padre" or (
        g.usuario["perfil"] == "coordenador" and g.usuario["grupo"] == "altar")

def missa_e_futura(missa):
    instante = agora()
    return (missa["data"], missa["hora"]) >= (instante.date().isoformat(), instante.strftime("%H:%M"))

def grupos_para_disponibilidade(grupo):
    """Equipes cujas celebrações abertas aparecem na aba de uma equipe.

    Coroinhas, acólitos e cerimoniários também respondem às celebrações do
    Altar geral, que reúnem o altar inteiro.
    """
    if grupo in GRUPOS_SERVIDORES and grupo != "altar":
        return (grupo, "altar")
    return (grupo,)

def respostas_para(missas):
    """Quem marcou que pode (sim) ou não pode (nao) servir em cada celebração.

    Só conta quem está ativo e ainda pertence a uma equipe da celebração:
    assim os números batem com quem realmente entra no sorteio.
    """
    ids = [m["id"] for m in missas]
    if not ids:
        return {}
    equipes = {m["id"]: equipes_da_escala(m["grupo"]) for m in missas}
    marcas = ",".join("?" for _ in ids)
    rows = get_db().execute(
        f"""SELECT d.missa_id,d.servidor_id,d.pode,u.nome,u.grupo,u.ativo
            FROM missa_disponiveis d JOIN usuarios u ON u.id=d.servidor_id
            WHERE d.missa_id IN ({marcas}) ORDER BY u.nome""", ids
    ).fetchall()
    saida = {mid: {"sim": [], "nao": []} for mid in ids}
    for r in rows:
        if r["ativo"] and r["grupo"] in equipes[r["missa_id"]]:
            saida[r["missa_id"]]["sim" if r["pode"] else "nao"].append(r)
    return saida

@app.route("/")
def index():
    grupo = grupo_selecionado(request.args.get("grupo", "altar"))
    instante = agora()
    hoje, hora = instante.date().isoformat(), instante.strftime("%H:%M")
    m = get_db().execute(
        """SELECT * FROM missas WHERE publicada=1 AND grupo=?
           AND (data>? OR (data=? AND hora>=?))
           ORDER BY data,hora,id LIMIT 60""",
        (grupo, hoje, hoje, hora)
    ).fetchall()
    equipes_abertas = grupos_para_disponibilidade(grupo)
    abertas = get_db().execute(
        f"""SELECT * FROM missas WHERE disponibilidade_aberta=1
            AND grupo IN ({','.join('?' for _ in equipes_abertas)})
            AND (data>? OR (data=? AND hora>=?))
            ORDER BY data,hora,id LIMIT 30""",
        (*equipes_abertas, hoje, hoje, hora)
    ).fetchall()
    nomes_por_grupo = {x["grupo"]: [s for s in todos_servidores(x["grupo"]) if s["ativo"]]
                       for x in abertas}
    return render_template("index.html", missas=m, escalas=escalas_para(m), avisos=avisos(grupo),
                           grupo=grupo, grupos_servidores=GRUPOS_SERVIDORES, abertas=abertas,
                           respostas=respostas_para(abertas), nomes_por_grupo=nomes_por_grupo)

@app.post("/disponibilidade/<int:mid>")
def marcar_disponibilidade(mid):
    """O próprio servidor escolhe o nome e diz se pode servir (sem login)."""
    db = get_db()
    missa = db.execute("SELECT * FROM missas WHERE id=?", (mid,)).fetchone()
    if not missa:
        abort(404)
    aba = request.form.get("aba", "")
    destino = url_for("index", grupo=aba if aba in GRUPOS else missa["grupo"])
    if not missa["disponibilidade_aberta"] or not missa_e_futura(missa):
        flash("As respostas para essa celebração já foram encerradas.", "erro")
        return redirect(destino)
    resposta = request.form.get("resposta", "")
    if resposta not in ("sim", "nao"):
        abort(400)
    try:
        sid = int(request.form.get("servidor_id", ""))
    except ValueError:
        flash("Escolha o seu nome na lista antes de responder.", "erro")
        return redirect(destino)
    servidor = next((s for s in todos_servidores(missa["grupo"]) if s["id"] == sid and s["ativo"]), None)
    if not servidor:
        abort(400)
    db.execute(
        """INSERT INTO missa_disponiveis(missa_id,servidor_id,pode) VALUES (?,?,?)
           ON CONFLICT(missa_id,servidor_id) DO UPDATE SET pode=excluded.pode""",
        (mid, sid, 1 if resposta == "sim" else 0),
    )
    db.commit()
    primeiro = servidor["nome"].split()[0]
    if resposta == "sim":
        flash(f"Obrigado, {primeiro}! Anotamos que você pode servir em “{missa['nome']}”.", "ok")
    else:
        flash(f"Tudo bem, {primeiro}. Anotamos que você não pode servir em “{missa['nome']}”.", "ok")
    return redirect(destino)

@app.route("/saude")
def saude():
    return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}

FALHAS = {}
@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if g.usuario:
        return redirect(url_for("painel"))
    if request.method == "POST":
        ip = request.remote_addr or "?"
        falhas, bloqueio = FALHAS.get(ip, (0, 0))
        if bloqueio > time.time():
            flash("Muitas tentativas. Tente novamente em alguns minutos.", "erro")
            return render_template("login.html"), 429
        login = request.form.get("usuario", "").strip()
        senha = request.form.get("senha", "")
        u = get_db().execute("SELECT * FROM usuarios WHERE usuario=?", (login,)).fetchone()
        if u and u["ativo"] and u["perfil"] in ("padre", "coordenador") and check_password_hash(u["senha_hash"], senha):
            session.clear()
            session["usuario_id"] = u["id"]
            session.permanent = True
            FALHAS.pop(ip, None)
            return redirect(url_for("painel"))
        falhas += 1
        FALHAS[ip] = (falhas, time.time() + 300 if falhas >= 5 else 0)
        flash("Usuário ou senha inválidos.", "erro")
    return render_template("login.html")

@app.post("/sair")
def sair():
    session.clear()
    return redirect(url_for("index"))

@app.route("/painel")
@acesso("padre", "coordenador")
def painel():
    instante = agora()
    base = (instante.date().isoformat(), instante.date().isoformat(), instante.strftime("%H:%M"))
    filtro, equipes = filtro_grupos()
    parametros = base + equipes
    proximas = get_db().execute(
        """SELECT * FROM missas WHERE (data>? OR (data=? AND hora>=?))
           """ + filtro + " ORDER BY data,hora,id LIMIT 100", parametros
    ).fetchall()
    anteriores = get_db().execute(
        """SELECT * FROM missas WHERE (data<? OR (data=? AND hora<?))
           """ + filtro + " ORDER BY data DESC,hora DESC LIMIT 15", parametros
    ).fetchall()
    lista = proximas + anteriores
    return render_template("painel.html", proximas=proximas, anteriores=anteriores,
                           escalas=escalas_para(lista), avisos=avisos(),
                           respostas=respostas_para(lista))

def equipes_de_cadastro():
    return grupos_permitidos()

@app.route("/usuarios", methods=["GET", "POST"])
@acesso("padre", "coordenador")
def usuarios():
    db = get_db()
    perfil_novo = "coordenador" if g.usuario["perfil"] == "padre" else "servidor"
    equipes = equipes_de_cadastro()
    grupo = request.form.get("grupo", grupo_atual() or "altar")
    if request.method == "POST":
        if grupo not in equipes:
            abort(400)
        nome = request.form.get("nome", "").strip()
        if not (2 <= len(nome) <= 100):
            flash("Informe um nome entre 2 e 100 caracteres.", "erro")
        elif perfil_novo == "servidor":
            # Identificadores internos aleatórios: não são contas e nunca permitem login.
            identificador = "servidor_" + secrets.token_hex(16)
            db.execute(
                "INSERT INTO usuarios (nome,usuario,senha_hash,perfil,criado_por,grupo) VALUES (?,?,?,?,?,?)",
                (nome, identificador, generate_password_hash(secrets.token_urlsafe(48)), "servidor", g.usuario["id"], grupo)
            )
            db.commit()
            flash(f"Servidor cadastrado em {GRUPOS[grupo]}.", "ok")
            return redirect(url_for("usuarios"))
        else:
            login = request.form.get("usuario", "").strip().lower()
            senha = request.form.get("senha", "")
            if not (3 <= len(login) <= 40 and login.replace("_", "").replace("-", "").isalnum()):
                flash("Usuário inválido (3 a 40 caracteres).", "erro")
            elif len(senha) < 12:
                flash("A senha deve ter pelo menos 12 caracteres.", "erro")
            elif db.execute("SELECT id FROM usuarios WHERE usuario=?", (login,)).fetchone():
                flash("Esse nome de usuário já existe.", "erro")
            else:
                db.execute(
                    "INSERT INTO usuarios (nome,usuario,senha_hash,perfil,criado_por,grupo) VALUES (?,?,?,?,?,?)",
                    (nome, login, generate_password_hash(senha), perfil_novo, g.usuario["id"], grupo)
                )
                db.commit()
                flash("Coordenador cadastrado.", "ok")
                return redirect(url_for("usuarios"))
    marcas = ",".join("?" for _ in equipes)
    pessoas = db.execute(
        f"SELECT id,nome,usuario,ativo,grupo FROM usuarios WHERE perfil=? AND grupo IN ({marcas}) ORDER BY nome",
        (perfil_novo, *equipes),
    ).fetchall()
    # O padre cadastra coordenadores, mas também promove e rebaixa os servidores do altar.
    servidores_altar = []
    if g.usuario["perfil"] == "padre":
        servidores_altar = db.execute(
            f"""SELECT id,nome,ativo,grupo FROM usuarios WHERE perfil='servidor'
                AND grupo IN ({','.join('?' for _ in GRUPOS_SERVIDORES)}) ORDER BY nome""",
            tuple(GRUPOS_SERVIDORES),
        ).fetchall()
    return render_template("usuarios.html", pessoas=pessoas, perfil_novo=perfil_novo,
                           equipes=equipes, grupo=grupo, pode_mudar=pode_mudar_equipe(),
                           grupos_servidores=GRUPOS_SERVIDORES, servidores_altar=servidores_altar)

@app.post("/usuarios/<int:uid>/equipe")
@acesso("padre", "coordenador")
def mudar_equipe(uid):
    """Promove ou rebaixa um servidor entre as equipes do altar."""
    if not pode_mudar_equipe():
        abort(403)
    novo = request.form.get("grupo", "")
    if novo not in GRUPOS_SERVIDORES:
        abort(400)
    db = get_db()
    pessoa = db.execute("SELECT * FROM usuarios WHERE id=? AND perfil='servidor'", (uid,)).fetchone()
    if not pessoa or pessoa["grupo"] not in GRUPOS_SERVIDORES:
        abort(404)
    if pessoa["grupo"] == novo:
        flash(f"{pessoa['nome']} já está em {GRUPOS[novo]}.", "ok")
        return redirect(url_for("usuarios"))
    db.execute("UPDATE usuarios SET grupo=? WHERE id=?", (novo, uid))
    db.commit()
    antes, depois = ESCADA_ALTAR.get(pessoa["grupo"]), ESCADA_ALTAR.get(novo)
    if antes and depois:
        tipo = "Promoção feita" if depois > antes else "Rebaixamento feito"
    else:
        tipo = "Mudança feita"
    flash(f"{tipo}: {pessoa['nome']} agora está em {GRUPOS[novo]}.", "ok")
    return redirect(url_for("usuarios"))

@app.post("/usuarios/<int:uid>/alternar")
@acesso("padre", "coordenador")
def alternar_usuario(uid):
    permitido = "coordenador" if g.usuario["perfil"] == "padre" else "servidor"
    db = get_db()
    pessoa = db.execute("SELECT * FROM usuarios WHERE id=? AND perfil=?", (uid, permitido)).fetchone()
    if not pessoa or pessoa["grupo"] not in equipes_de_cadastro():
        abort(404)
    db.execute("UPDATE usuarios SET ativo=? WHERE id=?", (0 if pessoa["ativo"] else 1, uid))
    db.commit()
    flash("Situação atualizada.", "ok")
    return redirect(url_for("usuarios"))

def equipes_da_escala(grupo):
    """Equipes cujos servidores podem entrar na escala de uma celebração.

    Uma celebração do Altar geral pode reunir servidores de todo o altar.
    """
    return tuple(GRUPOS_SERVIDORES) if grupo == "altar" else (grupo,)

def todos_servidores(grupo):
    equipes = equipes_da_escala(grupo)
    marcas = ",".join("?" for _ in equipes)
    return get_db().execute(
        f"SELECT id,nome,ativo,grupo FROM usuarios WHERE perfil='servidor' AND grupo IN ({marcas}) ORDER BY nome",
        equipes,
    ).fetchall()

def sortear(db, mid, disponiveis, quantidade, data_missa, funcoes):
    """Rodízio ponderado: servidores com menos escalas nos últimos 60 dias têm preferência."""
    limite = (date.fromisoformat(data_missa) - timedelta(days=60)).isoformat()
    historico = db.execute(
        """SELECT e.servidor_id,COUNT(*) AS n FROM escala e
           JOIN missas m ON m.id=e.missa_id WHERE m.id!=? AND m.data>=?
           GROUP BY e.servidor_id""", (mid, limite)
    ).fetchall()
    contagens = {r["servidor_id"]: r["n"] for r in historico}
    rng = random.SystemRandom()
    candidatos = list(dict.fromkeys(disponiveis))
    escolhidos = []
    for _ in range(min(quantidade, len(candidatos))):
        pesos = [1.0 / ((1 + contagens.get(cid, 0)) ** 2) for cid in candidatos]
        elegido = rng.choices(candidatos, weights=pesos, k=1)[0]
        escolhidos.append(elegido)
        candidatos.remove(elegido)
    rng.shuffle(escolhidos)
    funcoes_sorteadas = list(funcoes)
    rng.shuffle(funcoes_sorteadas)
    db.execute("DELETE FROM escala WHERE missa_id=?", (mid,))
    for ordem, servidor in enumerate(escolhidos):
        funcao = funcoes_sorteadas[ordem] if ordem < len(funcoes_sorteadas) else "Servidor"
        db.execute("INSERT INTO escala (missa_id,servidor_id,funcao,ordem) VALUES (?,?,?,?)",
                   (mid, servidor, funcao, ordem))

def dados_missa_form():
    nome = request.form.get("nome", "").strip()
    data_txt = request.form.get("data", "")
    hora = request.form.get("hora", "")
    quantidade = int(request.form.get("quantidade", "0"))
    recado = request.form.get("recado", "").strip()
    funcoes = [x.strip() for x in request.form.getlist("funcoes") if x.strip()]
    if not (2 <= len(nome) <= 100 and len(recado) <= 300 and 1 <= quantidade <= 30):
        raise ValueError("Nome, quantidade ou recado inválidos.")
    if len(funcoes) != quantidade or any(len(x) > 45 for x in funcoes):
        raise ValueError("Adicione uma função por vaga (até 30), com no máximo 45 caracteres.")
    data_obj = date.fromisoformat(data_txt)
    if data_obj < agora().date():
        raise ValueError("A celebração não pode começar em uma data passada.")
    datetime.strptime(hora, "%H:%M")
    return nome, data_obj, hora, quantidade, recado, funcoes

def inserir_missa(db, nome, dia, hora, quantidade, funcoes, recado, grupo, aberta):
    valores = (nome, dia.isoformat(), hora, quantidade, json.dumps(funcoes), recado,
               g.usuario["id"], grupo, 1 if aberta else 0)
    sql = """INSERT INTO missas(nome,data,hora,quantidade,funcoes,recado,criado_por,grupo,disponibilidade_aberta)
             VALUES (?,?,?,?,?,?,?,?,?)"""
    if database.POSTGRES:
        return db.execute(sql + " RETURNING id", valores).fetchone()["id"]
    return db.execute(sql, valores).lastrowid

@app.route("/missas/nova", methods=["GET", "POST"])
@acesso("padre", "coordenador")
def nova_missa():
    grupo = grupo_para_criar(request.args.get("grupo"))
    servidores = [s for s in todos_servidores(grupo) if s["ativo"]]
    if request.method == "POST":
        try:
            nome, inicial, hora, quantidade, recado, funcoes = dados_missa_form()
            # "abrir": os próprios servidores marcam se podem servir e o sorteio vem depois.
            # "sortear": o coordenador marca os disponíveis e o sorteio acontece na hora.
            modo = request.form.get("modo", "sortear")
            if modo not in ("abrir", "sortear"):
                raise ValueError("Escolha como a equipe será montada.")
            db = get_db()
            if modo == "abrir":
                inserir_missa(db, nome, inicial, hora, quantidade, funcoes, recado, grupo, aberta=True)
                db.commit()
                flash("Celebração criada! Ela já aparece na página de escalas para os servidores "
                      "marcarem se podem servir. Depois, abra “Ver respostas e sortear”.", "ok")
                return redirect(url_for("painel"))
            disponiveis = list(dict.fromkeys(int(x) for x in request.form.getlist("disponiveis")))
            validos = {x["id"] for x in servidores}
            if not disponiveis or not set(disponiveis).issubset(validos) or quantidade > len(disponiveis):
                raise ValueError("Selecione servidores ativos suficientes para a quantidade informada.")
            mid = inserir_missa(db, nome, inicial, hora, quantidade, funcoes, recado, grupo, aberta=False)
            for uid in disponiveis:
                db.execute("INSERT INTO missa_disponiveis(missa_id,servidor_id,pode) VALUES (?,?,1)", (mid, uid))
            sortear(db, mid, disponiveis, quantidade, inicial.isoformat(), funcoes)
            db.commit()
            flash("Celebração e escala criadas como rascunho. Revise antes de publicar.", "ok")
            return redirect(url_for("painel"))
        except (ValueError, OverflowError) as exc:
            get_db().rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "Dados inválidos.", "erro")
    return render_template("nova_missa.html", servidores=servidores, grupo=grupo,
                           equipes=grupos_permitidos())

def missa_ou_404(mid):
    item = get_db().execute("SELECT * FROM missas WHERE id=?", (mid,)).fetchone()
    return conferir_grupo(item)

@app.route("/missas/<int:mid>/editar", methods=["GET", "POST"])
@acesso("padre", "coordenador")
def editar_missa(mid):
    db = get_db()
    missa = missa_ou_404(mid)
    servidores = todos_servidores(missa["grupo"])
    atuais = escalas_para([missa])[mid]
    if request.method == "POST":
        acao = request.form.get("acao", "salvar")
        mensagem = "Escala atualizada."
        try:
            # O botão de sorteio da área de disponibilidade não envia o recado: mantém o atual.
            recado = request.form.get("recado")
            if recado is not None:
                recado = recado.strip()
                if len(recado) > 300:
                    raise ValueError("Recado muito longo.")
            if acao == "sortear":
                disponiveis = [r["servidor_id"] for r in db.execute(
                    "SELECT servidor_id FROM missa_disponiveis WHERE missa_id=? AND pode=1", (mid,)
                ).fetchall()]
                ativos = {s["id"] for s in servidores if s["ativo"]}
                disponiveis = [uid for uid in disponiveis if uid in ativos]
                if not disponiveis:
                    raise ValueError("Ninguém marcou que pode servir ainda. Espere as respostas "
                                     "ou monte a equipe manualmente abaixo.")
                vagas = missa["quantidade"]
                sortear(db, mid, disponiveis, min(vagas, len(disponiveis)),
                        missa["data"], json.loads(missa["funcoes"]))
                # Depois do sorteio as respostas se encerram; dá para reabrir se precisar.
                db.execute("UPDATE missas SET disponibilidade_aberta=0 WHERE id=?", (mid,))
                mensagem = "Sorteio feito e respostas encerradas. Confira a equipe e publique."
                if len(disponiveis) < vagas:
                    mensagem += (f" Atenção: só {len(disponiveis)} pessoa(s) podiam servir "
                                 f"para {vagas} vagas.")
            else:
                ids_raw = request.form.getlist("servidor_id")
                funcoes = request.form.getlist("funcao")
                if len(ids_raw) != len(funcoes) or len(ids_raw) > 30:
                    raise ValueError("A escala enviada é inválida.")
                ids = [int(x) for x in ids_raw if x]
                permitidos = {s["id"] for s in servidores if s["ativo"]} | {
                    r["servidor_id"] for r in atuais
                }
                if len(set(ids)) != len(ids) or not set(ids).issubset(permitidos):
                    raise ValueError("Servidor inválido ou duplicado.")
                if any(len(f.strip()) > 45 for f in funcoes):
                    raise ValueError("Nome de função muito longo.")
                db.execute("DELETE FROM escala WHERE missa_id=?", (mid,))
                ordem = 0
                for raw, funcao in zip(ids_raw, funcoes):
                    if raw:
                        db.execute(
                            "INSERT INTO escala(missa_id,servidor_id,funcao,ordem) VALUES (?,?,?,?)",
                            (mid, int(raw), funcao.strip() or "Servidor", ordem)
                        )
                        ordem += 1
                if acao == "publicar" and not ids:
                    raise ValueError("Inclua pelo menos um servidor antes de publicar.")
                if acao == "publicar":
                    db.execute("UPDATE missas SET publicada=1 WHERE id=?", (mid,))
            if recado is not None:
                db.execute("UPDATE missas SET recado=? WHERE id=?", (recado, mid))
            db.commit()
            flash(mensagem, "ok")
            return redirect(url_for("editar_missa", mid=mid))
        except (ValueError, OverflowError) as exc:
            db.rollback()
            flash(str(exc) if isinstance(exc, ValueError) else "Dados inválidos.", "erro")
    missa = missa_ou_404(mid)
    respostas = respostas_para([missa])[mid]
    responderam = {r["servidor_id"] for r in respostas["sim"] + respostas["nao"]}
    sem_resposta = [s for s in servidores if s["ativo"] and s["id"] not in responderam]
    return render_template("editar_missa.html", missa=missa,
                           escala=escalas_para([missa])[mid], servidores=servidores,
                           respostas=respostas, sem_resposta=sem_resposta)

@app.post("/missas/<int:mid>/disponibilidade")
@acesso("padre", "coordenador")
def alternar_disponibilidade(mid):
    """Abre ou encerra as respostas dos servidores para uma celebração."""
    missa = missa_ou_404(mid)
    db = get_db()
    novo = 0 if missa["disponibilidade_aberta"] else 1
    db.execute("UPDATE missas SET disponibilidade_aberta=? WHERE id=?", (novo, mid))
    db.commit()
    flash("Respostas abertas: os servidores já podem marcar se podem servir." if novo
          else "Respostas encerradas.", "ok")
    return redirect(url_for("editar_missa", mid=mid))

@app.post("/missas/<int:mid>/publicacao")
@acesso("padre", "coordenador")
def publicacao(mid):
    missa = missa_ou_404(mid)
    db = get_db()
    novo = 0 if missa["publicada"] else 1
    if novo and not db.execute("SELECT id FROM escala WHERE missa_id=? LIMIT 1", (mid,)).fetchone():
        flash("Não é possível publicar uma escala vazia.", "erro")
    else:
        db.execute("UPDATE missas SET publicada=? WHERE id=?", (novo, mid))
        db.commit()
        flash("Publicação atualizada.", "ok")
    return redirect(url_for("painel"))

@app.post("/missas/<int:mid>/excluir")
@acesso("padre", "coordenador")
def excluir_missa(mid):
    missa_ou_404(mid)
    db = get_db()
    db.execute("DELETE FROM escala WHERE missa_id=?", (mid,))
    db.execute("DELETE FROM missa_disponiveis WHERE missa_id=?", (mid,))
    db.execute("DELETE FROM missas WHERE id=?", (mid,))
    db.commit()
    flash("Celebração excluída.", "ok")
    return redirect(url_for("painel"))

@app.route("/avisos/novo", methods=["GET", "POST"])
@acesso("padre", "coordenador")
def novo_aviso():
    if request.method == "POST":
        titulo = request.form.get("titulo", "").strip()
        mensagem = request.form.get("mensagem", "").strip()
        if not (2 <= len(titulo) <= 80 and 2 <= len(mensagem) <= 600):
            flash("O aviso precisa de título e mensagem válidos.", "erro")
        else:
            db = get_db()
            db.execute("INSERT INTO avisos(titulo,mensagem,criado_por,grupo) VALUES (?,?,?,?)",
                       (titulo,mensagem,g.usuario["id"], grupo_para_criar(request.form.get("grupo"))))
            db.commit()
            flash("Aviso publicado.", "ok")
            return redirect(url_for("painel"))
    return render_template("novo_aviso.html", equipes=grupos_permitidos(),
                           grupo=request.form.get("grupo", grupo_atual() or "altar"))

@app.post("/avisos/<int:aid>/excluir")
@acesso("padre", "coordenador")
def excluir_aviso(aid):
    db = get_db()
    conferir_grupo(db.execute("SELECT grupo FROM avisos WHERE id=?", (aid,)).fetchone())
    db.execute("DELETE FROM avisos WHERE id=?", (aid,))
    db.commit()
    flash("Aviso removido.", "ok")
    return redirect(url_for("painel"))

if __name__ == "__main__":
    app.run(debug=not bool(os.environ.get("PRODUCAO")))
