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

if __name__ == "__main__":
    unittest.main()
