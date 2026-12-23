"""Pruebas contra un servidor IMAP mínimo en local, con el imaplib real."""
import hashlib
import imaplib
import re
import shutil
import socketserver
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

import almacen
import copia_correo as cc

FECHA = "05-Jan-2024 10:00:00 +0100"


def correo(n, ident=True):
    cabecera = f"Message-ID: <{n}@prueba>\r\n" if ident else ""
    return f"{cabecera}Subject: m{n}\r\n\r\ncuerpo {n}\r\n".encode()


class Manejador(socketserver.StreamRequestHandler):
    def responder(self, texto):
        self.wfile.write(texto.encode() + b"\r\n")

    def handle(self):
        carpetas = self.server.carpetas
        actual = None
        self.responder("* OK listo")
        while True:
            linea = self.rfile.readline().decode().rstrip("\r\n")
            if not linea:
                return
            etiqueta, orden, *resto = linea.split(" ", 2)
            resto = resto[0] if resto else ""
            orden = orden.upper()
            if orden == "CAPABILITY":
                self.responder("* CAPABILITY IMAP4rev1"
                               + (" UIDPLUS" if self.server.uidplus else "")
                               + (" X-GM-EXT-1" if self.server.gmail else ""))
            elif orden == "LIST":
                for nombre in carpetas:
                    marcas = self.server.marcas.get(nombre, "\\HasNoChildren")
                    self.responder(f'* LIST ({marcas}) "{self.server.separador}" "{nombre}"')
            elif orden in ("SELECT", "EXAMINE"):
                actual = resto.strip('"')
                if actual not in carpetas:
                    self.responder(f"{etiqueta} NO no existe")
                    continue
                self.server.ordenes.append(orden)
                self.responder(f"* {len(carpetas[actual])} EXISTS")
                self.responder(f"* OK [UIDVALIDITY {self.server.validez}] ok")
            elif orden == "CREATE":
                carpetas.setdefault(resto.strip('"'), [])
            elif orden == "APPEND":
                m = re.match(r'"([^"]*)"(?: \(([^)]*)\))?(?: "([^"]*)")? \{(\d+)\}', resto)
                self.responder("+ adelante")
                cuerpo = self.rfile.read(int(m[4]))
                self.rfile.readline()
                if self.server.rechaza_cuerpo and self.server.rechaza_cuerpo in cuerpo:
                    self.responder(f"{etiqueta} BAD rechazado")
                    continue
                if self.server.rechaza_marcas and m[2]:
                    self.responder(f"{etiqueta} NO marcas no admitidas")
                    continue
                if self.server.cortar_antes_append:
                    self.server.cortar_antes_append -= 1
                    return  # corta sin guardar el mensaje
                carpetas[m[1]].append((cuerpo, m[2] or "", m[3] or FECHA))
                if self.server.cortar_tras_append:
                    self.server.cortar_tras_append -= 1
                    return  # guarda el mensaje y corta sin contestar
            elif orden == "UID":
                sub, args = resto.split(" ", 1)
                mensajes = carpetas[actual]
                if sub.upper() == "SEARCH" and self.server.rechaza_search:
                    self.responder(f"{etiqueta} NO ocupado")
                    continue
                if sub == "STORE":
                    uids, flags = args.split(" ", 1)
                    self.server.ordenes.append((actual, sub, uids, flags))
                    self.server.marcados.update((actual, int(u)) for u in uids.split(","))
                elif sub == "EXPUNGE":
                    self.server.ordenes.append((actual, sub, args))
                    self.server.eliminados.update(self.server.marcados.intersection(
                        (actual, int(u)) for u in args.split(",")))
                elif sub == "SEARCH" and args.startswith("UID "):
                    vivos = [u for u in args[4:].split(",")
                             if (actual, int(u)) not in self.server.eliminados]
                    self.responder("* SEARCH" + (" " + " ".join(vivos) if vivos else ""))
                elif sub.upper() == "SEARCH":
                    self.responder("* SEARCH " + " ".join(map(str, range(1, len(mensajes) + 1))))
                else:
                    uids, que = args.split(" ", 1)
                    if "BODY.PEEK[])" in que and str(self.server.veneno) in uids.split(","):
                        self.responder(f"{etiqueta} NO no se puede leer")
                        continue
                    for uid in map(int, uids.split(",")):
                        cuerpo, flags, fecha = mensajes[uid - 1]
                        if "BODY.PEEK" in que:
                            if "HEADER" in que:
                                cabecera = re.split(rb"\r?\n\r?\n", cuerpo)[0]
                                cuerpo = b"".join(
                                    linea + b"\r\n" for linea in cabecera.splitlines()
                                    if linea.lower().startswith((b"message-id:", b"date:", b"subject:"))
                                ) + b"\r\n"
                            self.wfile.write(
                                f"* {uid} FETCH (UID {uid} BODY[] {{{len(cuerpo)}}}\r\n".encode()
                                + cuerpo + b")\r\n")
                        elif "X-GM-MSGID" in que:
                            ident = int(hashlib.sha1(cuerpo).hexdigest()[:12], 16)
                            self.responder(f"* {uid} FETCH (X-GM-MSGID {ident} UID {uid})")
                        else:
                            self.responder(
                                f'* {uid} FETCH (UID {uid} FLAGS ({flags}) INTERNALDATE '
                                f'"{fecha}" RFC822.SIZE {len(cuerpo)})')
            elif orden == "LOGOUT":
                self.responder("* BYE")
                self.responder(f"{etiqueta} OK")
                return
            self.responder(f"{etiqueta} OK hecho")


class Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, carpetas):
        super().__init__(("127.0.0.1", 0), Manejador)
        self.carpetas = carpetas
        self.ordenes = []
        self.marcas = {}
        self.separador = "."
        self.validez = 7
        self.gmail = False
        self.uidplus = False
        self.marcados = set()
        self.eliminados = set()
        self.veneno = None
        self.rechaza_search = self.rechaza_marcas = False
        self.rechaza_cuerpo = None
        self.cortar_tras_append = self.cortar_antes_append = 0
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Pruebas(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.origen = self.servidor({
            "INBOX": [(correo(1), "\\Seen", FECHA), (correo(2, ident=False), "", FECHA)],
            "INBOX.Env&AO0-os": [(correo(3), "\\Seen \\Recent", FECHA)],
            "INBOX.Vac&AO0-a": [],
        })

    def servidor(self, carpetas):
        s = Servidor(carpetas)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s

    def buzon(self, servidor):
        b = cc.Buzon("127.0.0.1", servidor.server_address[1], "a@b.c", "x",
                     conexion=lambda h, p: imaplib.IMAP4(h, p, timeout=10))
        self.addCleanup(b.cerrar)
        return b

    def copiar(self):
        return cc.copiar_buzon(self.buzon(self.origen), self.tmp / "a@b.c", aviso=lambda t: None)

    def test_copia_completa_en_solo_lectura(self):
        resumen = self.copiar()
        self.assertTrue(resumen["completo"])
        self.assertEqual([2, 1, 0], [f["copiados"] for f in resumen["carpetas"]])
        self.assertEqual("INBOX.Envíos", resumen["carpetas"][1]["carpeta"])
        cuerpos = sorted(p.read_bytes() for p in self.tmp.rglob("*.eml"))
        self.assertEqual(sorted(correo(n, n != 2) for n in (1, 2, 3)), cuerpos)
        self.assertEqual({"EXAMINE"}, set(self.origen.ordenes))
        self.assertEqual((3, sum(map(len, cuerpos)), []), cc.verificar(self.tmp))

    def test_repetir_solo_baja_lo_que_falta_y_conserva_lo_borrado(self):
        self.copiar()
        next(self.tmp.rglob("7-1.eml")).write_bytes(b"cortado")
        self.assertEqual(1, len(cc.verificar(self.tmp)[2]))
        self.assertEqual(1, sum(f["nuevos"] for f in self.copiar()["carpetas"]))
        self.assertEqual([], cc.verificar(self.tmp)[2])
        del self.origen.carpetas["INBOX"][1]
        self.copiar()
        self.assertEqual(3, len(list(self.tmp.rglob("*.eml"))))

    def test_restaurar_crea_carpetas_y_no_duplica(self):
        self.copiar()
        nuevo = self.servidor({"INBOX": []})
        for esperado in ((3, 0, 0), (0, 3, 0)):
            resultado = cc.restaurar_buzon(self.buzon(nuevo), self.tmp / "a@b.c",
                                           aviso=lambda t: None)
            self.assertEqual(esperado, resultado)
        self.assertEqual(set(self.origen.carpetas), set(nuevo.carpetas))
        cuerpo, flags, fecha = nuevo.carpetas["INBOX.Env&AO0-os"][0]
        self.assertEqual((correo(3), "\\Seen", FECHA), (cuerpo, flags, fecha))

    def test_clave_guardada_evita_preguntar(self):
        datos = ("prueba.invalid", "copia-correo-test@prueba.invalid")
        self.addCleanup(almacen.borrar, *datos)
        almacen.guardar(*datos, "valor-ficticio-ñ")
        self.assertEqual("valor-ficticio-ñ", almacen.leer(*datos))
        self.assertTrue(almacen.borrar(*datos))
        self.assertIsNone(almacen.leer(*datos))

        class Guardadas:
            leer = staticmethod(lambda servidor, cuenta: "x")

        puerto = self.origen.server_address[1]
        with mock.patch("getpass.getpass", side_effect=AssertionError("no debe preguntar")):
            buzones, saltadas = cc.pedir_acceso(
                "127.0.0.1", puerto, ["a@b.c"], guardadas=Guardadas,
                conexion=lambda h, p: imaplib.IMAP4(h, p, timeout=10))
        self.assertEqual((["a@b.c"], []), ([c for c, _ in buzones], saltadas))
        buzones[0][1].cerrar()

    def test_generar_y_leer_el_bloc(self):
        bloc = self.tmp / "claves.txt"
        cc.generar_claves(["a@b.c", "d@b.c"], bloc)
        leidas = cc.DeArchivo(bloc)
        self.assertEqual(20, len(leidas.leer("s", "a@b.c")))
        self.assertNotEqual(leidas.leer("s", "a@b.c"), leidas.leer("s", "d@b.c"))
        with self.assertRaises(FileExistsError):
            cc.generar_claves(["a@b.c"], bloc)


if __name__ == "__main__":
    unittest.main()
