"""Teste de fumaça: nenhum servidor pré-cadastrado; login e cadastro por papéis."""
import os
import tempfile
import unittest

_temp = tempfile.TemporaryDirectory()
os.environ["DATA_DIR"] = _temp.name
os.environ["PADRE_USER"] = "padre_teste"
os.environ["PADRE_PASSWORD"] = "senha-forte-de-teste-123"
os.environ["SECRET_KEY"] = "chave-muito-forte-exclusiva-de-teste-123456789"
os.environ.pop("DATABASE_URL", None)
os.environ.pop("PRODUCAO", None)

from app import app
import database

class AplicacaoTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def _post(self, path, data):
        with self.client.session_transaction() as s:
            token = s.get("csrf")
        return self.client.post(path, data={"csrf_token": token, **data}, follow_redirects=True)

    def test_pagina_publica_e_saude(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/saude").data, b"ok")
        self.assertNotIn(b"Quiz", self.client.get("/").data)

    def test_fluxo_padre_coordenador_servidor(self):
        self.assertEqual(self.client.get("/usuarios").status_code, 302)
        self.client.get("/entrar")
        resp = self._post("/entrar", {"usuario":"padre_teste","senha":"senha-forte-de-teste-123"})
        self.assertEqual(resp.status_code, 200)
        resp = self._post("/usuarios", {"nome":"Coordenador Exemplo","usuario":"coord_demo","senha":"senha-coordenador-123"})
        self.assertEqual(resp.status_code, 200)
        with app.app_context():
            c = database.conectar()
            self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM usuarios WHERE perfil='servidor'").fetchone()["n"], 0)
            c.close()
        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario":"coord_demo","senha":"senha-coordenador-123"})
        resp = self._post("/usuarios", {"nome":"Servidor Exemplo"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Servidor Exemplo", resp.data)
        self.assertNotIn(b"@servidor_", resp.data)
        self.assertIn('value="coroinhas"', resp.get_data(as_text=True))
        self.assertNotIn('value="leitor"', resp.get_data(as_text=True))
        with app.app_context():
            c = database.conectar()
            servidor_id = c.execute("SELECT id FROM usuarios WHERE perfil='servidor' AND nome='Servidor Exemplo'").fetchone()["id"]
            c.close()
        resp = self._post("/missas/nova", {
            "nome":"Missa de teste", "data":"2099-05-20","hora":"18:00",
            "quantidade":"1","disponiveis":str(servidor_id),"funcoes":"Missal","recado":"Chegar cedo"
        })
        self.assertEqual(resp.status_code, 200)
        with app.app_context():
            c = database.conectar()
            self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM missas").fetchone()["n"], 1)
            self.assertEqual(c.execute("SELECT COUNT(*) AS n FROM escala").fetchone()["n"], 1)
            c.close()
        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario":"padre_teste","senha":"senha-forte-de-teste-123"})
        self._post("/usuarios", {"nome":"Coordenador Leitores","usuario":"coord_leitor","senha":"senha-leitores-123","grupo":"leitor"})
        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario":"coord_leitor","senha":"senha-leitores-123"})
        self.assertEqual(self.client.get("/missas/1/editar").status_code, 404)
        self.assertNotIn(b"Servidor Exemplo", self.client.get("/usuarios").data)
        resposta = self._post("/usuarios", {"nome": "Equipe indevida", "grupo": "coroinhas"})
        self.assertEqual(resposta.status_code, 400)
        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario": "coord_demo", "senha": "senha-coordenador-123"})
        resposta = self._post("/usuarios", {"nome": "Servidor Coroinha", "grupo": "coroinhas"})
        self.assertIn("Servidor Coroinha</strong><small>Coroinhas</small>", resposta.get_data(as_text=True))

    def test_separacao_das_equipes_de_servidores(self):
        self.client.get("/entrar")
        self._post("/entrar", {"usuario": "padre_teste", "senha": "senha-forte-de-teste-123"})
        resposta = self._post("/usuarios", {
            "nome": "Coordenação de Acólitos", "usuario": "coord_acolitos",
            "senha": "senha-acolitos-123", "grupo": "acolitos",
        })
        self.assertIn("Coordenação de Acólitos", resposta.get_data(as_text=True))

        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario": "coord_acolitos", "senha": "senha-acolitos-123"})
        resposta = self._post("/usuarios", {"nome": "Servidor dos Acólitos"})
        self.assertIn("Servidor dos Acólitos", resposta.get_data(as_text=True))
        db = database.conectar()
        try:
            servidor = db.execute("SELECT id,grupo FROM usuarios WHERE nome=?", ("Servidor dos Acólitos",)).fetchone()
            self.assertEqual(servidor["grupo"], "acolitos")
        finally:
            db.close()

        self._post("/missas/nova?grupo=leitor", {
            "nome": "Missa dos Acólitos", "data": "2099-06-01", "hora": "10:00",
            "quantidade": "1", "disponiveis": str(servidor["id"]), "funcoes": "Missal",
        })
        db = database.conectar()
        try:
            missa = db.execute("SELECT id,grupo FROM missas WHERE nome=?", ("Missa dos Acólitos",)).fetchone()
            self.assertEqual(missa["grupo"], "acolitos")
        finally:
            db.close()
        self.assertNotIn("Missa dos Acólitos", self.client.get("/?grupo=acolitos").get_data(as_text=True))
        self._post(f"/missas/{missa['id']}/publicacao", {})
        self._post("/avisos/novo", {"titulo": "Ensaio dos Acólitos", "mensagem": "Trazer o missal."})
        self._post("/sair", {})

        pagina = self.client.get("/?grupo=acolitos").get_data(as_text=True)
        self.assertIn("Missa dos Acólitos", pagina)
        self.assertIn("Ensaio dos Acólitos", pagina)
        for grupo in ("coroinhas", "cerimoniarios", "altar", "leitor"):
            pagina = self.client.get(f"/?grupo={grupo}").get_data(as_text=True)
            self.assertNotIn("Missa dos Acólitos", pagina)
            self.assertNotIn("Ensaio dos Acólitos", pagina)

    def _entrar(self, usuario, senha):
        self._post("/sair", {})
        self.client.get("/entrar")
        self._post("/entrar", {"usuario": usuario, "senha": senha})

    def _buscar(self, sql, params=()):
        db = database.conectar()
        try:
            return db.execute(sql, params).fetchone()
        finally:
            db.close()

    def test_supervisao_do_altar_geral(self):
        """O coordenador do Altar geral comanda coroinhas, acólitos e cerimoniários."""
        self._entrar("padre_teste", "senha-forte-de-teste-123")
        self._post("/usuarios", {"nome": "Coordenação do Altar", "usuario": "coord_altar",
                                 "senha": "senha-altar-geral-123", "grupo": "altar"})
        self._post("/usuarios", {"nome": "Coordenação dos Coroinhas", "usuario": "coord_coroinhas",
                                 "senha": "senha-coroinhas-123", "grupo": "coroinhas"})
        self._post("/usuarios", {"nome": "Coordenação dos Ministros", "usuario": "coord_ministros",
                                 "senha": "senha-ministros-123", "grupo": "leitor"})

        # Coordenador dos coroinhas cria a própria celebração.
        self._entrar("coord_coroinhas", "senha-coroinhas-123")
        self._post("/usuarios", {"nome": "Pedro Coroinha"})
        pedro = self._buscar("SELECT id FROM usuarios WHERE nome=?", ("Pedro Coroinha",))["id"]
        self._post("/missas/nova", {"nome": "Missa dos Coroinhas", "data": "2099-07-01", "hora": "09:00",
                                    "quantidade": "1", "disponiveis": str(pedro), "funcoes": "Turíbulo"})
        missa_coroinhas = self._buscar("SELECT id,grupo FROM missas WHERE nome=?", ("Missa dos Coroinhas",))
        self.assertEqual(missa_coroinhas["grupo"], "coroinhas")

        # Ministros têm uma celebração que o altar não deve enxergar.
        self._entrar("coord_ministros", "senha-ministros-123")
        self._post("/usuarios", {"nome": "Marta Ministra"})
        marta = self._buscar("SELECT id FROM usuarios WHERE nome=?", ("Marta Ministra",))["id"]
        self._post("/missas/nova", {"nome": "Missa dos Ministros", "data": "2099-07-02", "hora": "09:00",
                                    "quantidade": "1", "disponiveis": str(marta), "funcoes": "Leitura"})
        missa_ministros = self._buscar("SELECT id FROM missas WHERE nome=?", ("Missa dos Ministros",))["id"]

        self._entrar("coord_altar", "senha-altar-geral-123")
        painel = self.client.get("/painel").get_data(as_text=True)
        self.assertIn("Missa dos Coroinhas", painel)
        self.assertNotIn("Missa dos Ministros", painel)
        self.assertEqual(self.client.get(f"/missas/{missa_coroinhas['id']}/editar").status_code, 200)
        self.assertEqual(self.client.get(f"/missas/{missa_ministros}/editar").status_code, 404)

        # Cria celebrações e avisos para as equipes do altar, mas não para os ministros.
        self._post("/usuarios", {"nome": "Ana Cerimoniária", "grupo": "cerimoniarios"})
        ana = self._buscar("SELECT id FROM usuarios WHERE nome=?", ("Ana Cerimoniária",))["id"]
        self._post("/missas/nova?grupo=cerimoniarios", {
            "nome": "Missa dos Cerimoniários", "data": "2099-07-03", "hora": "10:00",
            "quantidade": "1", "disponiveis": str(ana), "funcoes": "Mestre de cerimônias"})
        self.assertEqual(self._buscar("SELECT grupo FROM missas WHERE nome=?",
                                      ("Missa dos Cerimoniários",))["grupo"], "cerimoniarios")
        self.assertEqual(self.client.get("/missas/nova?grupo=leitor").status_code, 400)
        self._post("/avisos/novo", {"titulo": "Ensaio dos Acólitos", "mensagem": "Sábado às 15h.",
                                    "grupo": "acolitos"})
        self.assertEqual(self._buscar("SELECT grupo FROM avisos WHERE titulo=?",
                                      ("Ensaio dos Acólitos",))["grupo"], "acolitos")

        # Uma celebração do Altar geral pode reunir servidores de todas as equipes do altar.
        pagina = self.client.get("/missas/nova?grupo=altar").get_data(as_text=True)
        self.assertIn("Pedro Coroinha", pagina)
        self.assertIn("Ana Cerimoniária", pagina)
        self.assertNotIn("Marta Ministra", pagina)
        self._post("/missas/nova?grupo=altar", {
            "nome": "Missa Solene", "data": "2099-07-04", "hora": "19:00", "quantidade": "2",
            "disponiveis": [str(pedro), str(ana)], "funcoes": ["Turíbulo", "Mestre de cerimônias"]})
        solene = self._buscar("SELECT id,grupo FROM missas WHERE nome=?", ("Missa Solene",))
        self.assertEqual(solene["grupo"], "altar")
        self.assertEqual(self._buscar("SELECT COUNT(*) AS n FROM escala WHERE missa_id=?",
                                      (solene["id"],))["n"], 2)

        # Pode desativar um servidor dos coroinhas.
        self._post(f"/usuarios/{pedro}/alternar", {})
        self.assertEqual(self._buscar("SELECT ativo FROM usuarios WHERE id=?", (pedro,))["ativo"], 0)

        # O coordenador dos coroinhas continua restrito à própria equipe.
        self._entrar("coord_coroinhas", "senha-coroinhas-123")
        self.assertEqual(self.client.get(f"/missas/{solene['id']}/editar").status_code, 404)
        self.assertNotIn("Missa dos Cerimoniários", self.client.get("/painel").get_data(as_text=True))
        self._post("/sair", {})

    def _id(self, nome):
        return self._buscar("SELECT id FROM usuarios WHERE nome=?", (nome,))["id"]

    def test_promover_e_rebaixar_servidores(self):
        """Só o padre e o coordenador do Altar geral mudam a equipe de um servidor."""
        self._entrar("padre_teste", "senha-forte-de-teste-123")
        self._post("/usuarios", {"nome": "Coord Altar Promo", "usuario": "coord_altar_promo",
                                 "senha": "senha-altar-promo-123", "grupo": "altar"})
        self._post("/usuarios", {"nome": "Coord Coroinhas Promo", "usuario": "coord_cor_promo",
                                 "senha": "senha-coroinhas-promo-123", "grupo": "coroinhas"})

        self._entrar("coord_altar_promo", "senha-altar-promo-123")
        self._post("/usuarios", {"nome": "Lucas Promovido", "grupo": "coroinhas"})
        lucas = self._id("Lucas Promovido")
        pagina = self.client.get("/usuarios").get_data(as_text=True)
        self.assertIn(f"/usuarios/{lucas}/equipe", pagina)

        resposta = self._post(f"/usuarios/{lucas}/equipe", {"grupo": "cerimoniarios"})
        self.assertIn("Promoção feita: Lucas Promovido agora está em Cerimoniários",
                      resposta.get_data(as_text=True))
        self.assertEqual(self._buscar("SELECT grupo FROM usuarios WHERE id=?", (lucas,))["grupo"], "cerimoniarios")
        resposta = self._post(f"/usuarios/{lucas}/equipe", {"grupo": "acolitos"})
        self.assertIn("Rebaixamento feito", resposta.get_data(as_text=True))
        # Não dá para mandar um servidor do altar para os Ministros.
        self.assertEqual(self._post(f"/usuarios/{lucas}/equipe", {"grupo": "leitor"}).status_code, 400)

        # Coordenador de uma equipe só não promove nem vê o seletor.
        self._entrar("coord_cor_promo", "senha-coroinhas-promo-123")
        self._post("/usuarios", {"nome": "Bia Coroinha"})
        bia = self._id("Bia Coroinha")
        self.assertNotIn("/equipe", self.client.get("/usuarios").get_data(as_text=True))
        self.assertEqual(self._post(f"/usuarios/{bia}/equipe", {"grupo": "cerimoniarios"}).status_code, 403)
        self.assertEqual(self._buscar("SELECT grupo FROM usuarios WHERE id=?", (bia,))["grupo"], "coroinhas")

        # O padre também promove, pela lista de servidores do altar.
        self._entrar("padre_teste", "senha-forte-de-teste-123")
        self.assertIn("Bia Coroinha", self.client.get("/usuarios").get_data(as_text=True))
        self._post(f"/usuarios/{bia}/equipe", {"grupo": "acolitos"})
        self.assertEqual(self._buscar("SELECT grupo FROM usuarios WHERE id=?", (bia,))["grupo"], "acolitos")
        self._post("/sair", {})

    def test_servidores_marcam_disponibilidade(self):
        """O coordenador abre a celebração, cada servidor responde e depois vem o sorteio."""
        self._entrar("padre_teste", "senha-forte-de-teste-123")
        self._post("/usuarios", {"nome": "Coord Acolitos Disp", "usuario": "coord_aco_disp",
                                 "senha": "senha-acolitos-disp-123", "grupo": "acolitos"})
        self._entrar("coord_aco_disp", "senha-acolitos-disp-123")
        for nome in ("Rafa Pode", "Gabi Pode", "Caio Nao Pode", "Duda Sem Resposta"):
            self._post("/usuarios", {"nome": nome})
        rafa, gabi, caio = self._id("Rafa Pode"), self._id("Gabi Pode"), self._id("Caio Nao Pode")

        self._post("/missas/nova", {"modo": "abrir", "nome": "Missa com Respostas", "data": "2099-08-01",
                                    "hora": "08:00", "quantidade": "2", "funcoes": ["Missal", "Velas"],
                                    "recado": "Chegar 30 min antes"})
        missa = self._buscar("SELECT * FROM missas WHERE nome=?", ("Missa com Respostas",))
        self.assertEqual(missa["disponibilidade_aberta"], 1)
        self.assertEqual(missa["publicada"], 0)
        self.assertIsNone(self._buscar("SELECT id FROM escala WHERE missa_id=?", (missa["id"],)))
        self.assertIn("Ver respostas e sortear", self.client.get("/painel").get_data(as_text=True))

        # Sem login, cada um escolhe o nome na página pública e responde.
        self._post("/sair", {})
        pagina = self.client.get("/?grupo=acolitos").get_data(as_text=True)
        self.assertIn("Você pode servir?", pagina)
        self.assertIn("Missa com Respostas", pagina)
        self.assertIn("Duda Sem Resposta", pagina)
        self.assertNotIn("Missa com Respostas", self.client.get("/?grupo=coroinhas").get_data(as_text=True))
        url = f"/disponibilidade/{missa['id']}"
        resposta = self._post(url, {"servidor_id": str(rafa), "resposta": "sim", "aba": "acolitos"})
        self.assertIn("Obrigado, Rafa!", resposta.get_data(as_text=True))
        self._post(url, {"servidor_id": str(gabi), "resposta": "nao"})
        self._post(url, {"servidor_id": str(gabi), "resposta": "sim"})  # mudou de ideia
        self._post(url, {"servidor_id": str(caio), "resposta": "nao"})
        respostas = self._buscar("SELECT SUM(pode) AS sim, COUNT(*) AS total FROM missa_disponiveis WHERE missa_id=?",
                                 (missa["id"],))
        self.assertEqual((respostas["sim"], respostas["total"]), (2, 3))
        # Nome sem escolher, servidor de outra equipe ou resposta inválida não passam.
        self.assertIn("Escolha o seu nome", self._post(url, {"servidor_id": "", "resposta": "sim"}).get_data(as_text=True))
        outro = self._buscar("SELECT id FROM usuarios WHERE perfil='servidor' AND grupo!='acolitos' LIMIT 1")
        if outro:
            self.assertEqual(self._post(url, {"servidor_id": str(outro["id"]), "resposta": "sim"}).status_code, 400)
        self.assertEqual(self._post(url, {"servidor_id": str(rafa), "resposta": "talvez"}).status_code, 400)

        # O coordenador vê as respostas e sorteia só entre quem pode.
        self._entrar("coord_aco_disp", "senha-acolitos-disp-123")
        pagina = self.client.get(f"/missas/{missa['id']}/editar").get_data(as_text=True)
        self.assertIn("Podem servir <span>2</span>", pagina)
        self.assertIn("Duda Sem Resposta", pagina)
        resposta = self._post(f"/missas/{missa['id']}/editar", {"acao": "sortear"})
        self.assertIn("Sorteio feito", resposta.get_data(as_text=True))
        db = database.conectar()
        try:
            escalados = {r["servidor_id"] for r in db.execute(
                "SELECT servidor_id FROM escala WHERE missa_id=?", (missa["id"],)).fetchall()}
        finally:
            db.close()
        self.assertEqual(escalados, {rafa, gabi})
        missa = self._buscar("SELECT * FROM missas WHERE id=?", (missa["id"],))
        self.assertEqual(missa["disponibilidade_aberta"], 0)
        self.assertEqual(self._buscar("SELECT recado FROM missas WHERE id=?", (missa["id"],))["recado"], "Chegar 30 min antes")

        # Depois do sorteio as respostas ficam encerradas, mas dá para reabrir.
        self._post("/sair", {})
        self.client.get("/?grupo=acolitos")
        resposta = self._post(url, {"servidor_id": str(caio), "resposta": "sim"})
        self.assertIn("já foram encerradas", resposta.get_data(as_text=True))
        self._entrar("coord_aco_disp", "senha-acolitos-disp-123")
        self._post(f"/missas/{missa['id']}/disponibilidade", {})
        self.assertEqual(self._buscar("SELECT disponibilidade_aberta FROM missas WHERE id=?",
                                      (missa["id"],))["disponibilidade_aberta"], 1)
        self._post("/sair", {})

    def test_servidores_do_altar_respondem_celebracao_geral(self):
        """Uma celebração do Altar geral aparece para coroinhas, acólitos e cerimoniários."""
        self._entrar("padre_teste", "senha-forte-de-teste-123")
        self._post("/usuarios", {"nome": "Coord Altar Disp", "usuario": "coord_altar_disp",
                                 "senha": "senha-altar-disp-123", "grupo": "altar"})
        self._entrar("coord_altar_disp", "senha-altar-disp-123")
        self._post("/usuarios", {"nome": "Teo Cerimoniario Disp", "grupo": "cerimoniarios"})
        self._post("/missas/nova?grupo=altar", {"modo": "abrir", "nome": "Vigília do Altar",
                                                "data": "2099-09-01", "hora": "20:00",
                                                "quantidade": "1", "funcoes": "Cruz"})
        self._post("/sair", {})
        pagina = self.client.get("/?grupo=cerimoniarios").get_data(as_text=True)
        self.assertIn("Vigília do Altar", pagina)
        self.assertIn("Teo Cerimoniario Disp", pagina)

if __name__ == "__main__":
    unittest.main()
