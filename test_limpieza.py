"""Pruebas con imaplib y el servidor local de test_copia_correo."""
import unittest
from unittest.mock import patch

import app_api
import copia_correo as cc
import limpieza
import test_copia_correo as base


class Limpieza(unittest.TestCase):
    servidor = base.Pruebas.servidor
    buzon = base.Pruebas.buzon

    def setUp(self):
        base.Pruebas.setUp(self)
        self.origen.uidplus = True
        self.origen.carpetas["Clientes.A"] = [
            (b"From: Ana <ana@example.org>\r\n" + base.correo(4), "", base.FECHA),
            (base.correo(5), "", "06-Jan-2024 00:01:00 +0100")]
        self.raiz = self.tmp / "a@b.c"
        self.assertTrue(base.Pruebas.copiar(self)["completo"])
        self.s = self.buzon(self.origen)
        self.r = {"borrados": 0, "pendientes": 0}

    def vista(self, **f):
        return limpieza.candidatas(self.s, self.raiz, {"carpeta": "*", **f},
                                   lambda p: None, lambda: False)[0]

    def ejecutar(self, plan):
        limpieza.ejecutar(self.s, self.raiz, plan, self.r, lambda p: None, lambda: False)

    def test_todo_el_buzon_y_no_otros_marcados(self):
        self.origen.marcados.add(("Clientes.A", 2))
        plan = self.vista(hasta="2024-01-05")
        self.assertNotIn("SELECT", self.origen.ordenes)
        self.assertFalse(self.origen.eliminados)
        self.ejecutar(plan)
        self.assertEqual(self.origen.eliminados, {("INBOX", 1), ("INBOX", 2),
                         ("INBOX.Env&AO0-os", 1), ("Clientes.A", 1)})
        self.assertEqual(4, self.r["borrados"])
        self.assertEqual(5, cc.verificar(self.raiz, completa=True)[0])

    def test_una_carpeta_y_filtros(self):
        plan = self.vista(carpeta=cc.nombre_en_disco("Clientes.A"), de="ANA@",
                          asunto="M4", desde="2024-01-05", hasta="2024-01-05")
        self.ejecutar(plan)
        self.assertEqual({("Clientes.A", 1)}, self.origen.eliminados)
        self.assertFalse(self.vista(kb="1000"))

    def test_cambio_uidvalidity(self):
        plan = self.vista()
        self.origen.validez += 1
        with self.assertRaises(limpieza.Riesgo):
            self.ejecutar(plan)
        self.assertFalse(self.origen.marcados)

    def test_sin_uidplus(self):
        self.origen.uidplus = False
        with self.assertRaises(limpieza.Riesgo):
            self.vista()

    def test_dano_entre_revision_y_borrado(self):
        plan = self.vista(asunto="m4")
        (self.raiz / cc.nombre_en_disco("Clientes.A") / "7-1.eml").write_bytes(b"roto")
        with self.assertRaises(limpieza.Riesgo):
            self.ejecutar(plan)
        self.assertFalse(self.origen.marcados)
        self.assertFalse(self.vista(asunto="m4"))

    def test_mismo_peso_distinto_contenido(self):
        plan = self.vista(asunto="m1")
        self.origen.carpetas["INBOX"][0] = (base.correo(8), "", base.FECHA)
        with self.assertRaises(limpieza.Riesgo):
            self.ejecutar(plan)
        self.assertFalse(self.origen.marcados)

    def test_token_un_solo_uso_y_filtros_inmutables(self):
        b = dict(id="x", servidor="local", usuario="a", puerto=143, correo="a@b.c", recordar=False)
        api = app_api.Api()
        api._lanzar = lambda d, f: f(lambda p: None, lambda: False)
        with (patch("app_api.bz.buscar", return_value=b),
              patch("app_api.bz.carpeta_de", return_value=self.raiz),
              patch("app_api.bz.carpeta_datos", return_value=self.tmp),
              patch("app_api.abrir_sesion", side_effect=lambda *a: self.buzon(self.origen))):
            vista = api.limpiar("x", {"carpeta": "*", "asunto": "m4"}, clave="x")
            r = api.limpiar("x", {"carpeta": "*"}, vista["token"])
            self.assertEqual(1, r["borrados"], r)
            self.assertIn("error", api.limpiar("x", {}, vista["token"]))
