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

import sqlite3

import app as aplicacao
from app import app
import database

class AplicacaoTests(unittest.TestCase):
    def setUp(self):
        aplicacao._FALHAS.clear()
        self.client = app.test_client()

    def _login(self, usuario, senha):
        self.client.get("/entrar")
        return self._post("/entrar", {"usuario": usuario, "senha": senha})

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

    def test_cabecalhos_de_seguranca(self):
        resp = self.client.get("/")
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
        self.assertEqual(resp.headers["X-Frame-Options"], "DENY")

    def test_post_sem_token_csrf_e_rejeitado(self):
        resp = self.client.post("/entrar", data={"usuario": "padre_teste", "senha": "senha-forte-de-teste-123"})
        self.assertEqual(resp.status_code, 400)

    def test_bloqueio_apos_falhas_de_login(self):
        self.client.get("/entrar")
        for _ in range(5):
            self._post("/entrar", {"usuario": "ninguem", "senha": "errada"})
        resp = self._post("/entrar", {"usuario": "padre_teste", "senha": "senha-forte-de-teste-123"})
        self.assertEqual(resp.status_code, 429)
        aplicacao._FALHAS.clear()

    def test_mensagens_de_erro_amigaveis(self):
        self._login("padre_teste", "senha-forte-de-teste-123")
        resp = self._post("/missas/nova", {"nome": "Teste", "data": "2099-05-20", "hora": "25:99",
                                           "quantidade": "1", "funcoes": "Missal"})
        self.assertIn("Informe um horário válido.", resp.get_data(as_text=True))
        resp = self._post("/missas/nova", {"nome": "Teste", "data": "não-é-data", "hora": "10:00",
                                           "quantidade": "x", "funcoes": "Missal"})
        self.assertIn("Informe uma quantidade de servidores válida.", resp.get_data(as_text=True))
        self._post("/sair", {})

    def test_nao_publica_escala_vazia(self):
        self._login("padre_teste", "senha-forte-de-teste-123")
        db = database.conectar()
        try:
            db.execute("INSERT INTO missas (nome,data,hora,quantidade,funcoes,recado,criado_por,grupo) "
                       "VALUES ('Vazia','2099-07-01','09:00',1,'[]','',1,'altar')")
            db.commit()
            mid = db.execute("SELECT id FROM missas WHERE nome='Vazia'").fetchone()["id"]
        finally:
            db.close()
        resp = self._post(f"/missas/{mid}/publicacao", {})
        self.assertIn("Não é possível publicar uma escala vazia.", resp.get_data(as_text=True))
        self._post("/sair", {})

    def test_sorteio_nao_repete_servidores(self):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.executescript(database.SCHEMA)
        for i in range(1, 6):
            c.execute("INSERT INTO usuarios (id,nome,usuario,senha_hash,perfil) VALUES (?,?,?,?, 'servidor')",
                      (i, f"Servidor {i}", f"s{i}", "x"))
        c.execute("INSERT INTO missas (id,nome,data,hora,quantidade,funcoes) VALUES (1,'M','2099-01-01','10:00',3,'[]')")
        aplicacao.sortear(c, 1, [1, 2, 3, 4, 5], 3, "2099-01-01", ["A", "B", "C"])
        linhas = c.execute("SELECT servidor_id, funcao FROM escala WHERE missa_id=1").fetchall()
        self.assertEqual(len(linhas), 3)
        self.assertEqual(len({r["servidor_id"] for r in linhas}), 3)
        self.assertEqual({r["funcao"] for r in linhas}, {"A", "B", "C"})
        c.close()

if __name__ == "__main__":
    unittest.main()
