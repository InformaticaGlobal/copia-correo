"""Lo que la ventana puede pedir. Sin nada de ventanas, para poder probarlo."""
import secrets
import time
import limpieza
import hashlib
import imaplib
import json
import os
import re
import shutil
import socket
import ssl
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path

import almacen
import buscar
import buzones as bz
import copia_correo as cc
import registro
import tareas
from registro import VERSION, log

AYUDA = "hola@thebits.net"
ENLACES = (f"mailto:{AYUDA}", "https://support.google.com/accounts/answer/185833?hl=es")
MARGEN_DISCO = 200_000_000
HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class Aviso(Exception):
    """Un fallo que se le puede contar al usuario tal cual."""


class ClaveRechazada(Aviso):
    pass


SIN_INTERNET = "No podemos conectar con ningún servidor. Comprueba que tienes internet."


def motivo(error, servidor):
    """Qué ha fallado, dicho para que se sepa qué corregir."""
    if isinstance(error, ssl.SSLCertVerificationError):
        return (f"La conexión con {servidor} no es segura: su certificado no vale. "
                "No se ha enviado la contraseña.")
    if isinstance(error, ssl.SSLError):
        return (f"{servidor} responde, pero sin conexión cifrada. "
                "Revisa el puerto IMAP (lo normal es 993).")
    if isinstance(error, (socket.gaierror, UnicodeError)):
        return (f"Servidor no encontrado: {servidor}. "
                "Revisa que está bien escrito y que tienes internet.")
    if isinstance(error, (TimeoutError, ConnectionRefusedError)):
        return (f"{servidor} no responde. Revisa el nombre del servidor y el puerto IMAP "
                "(lo normal es 993).")
    if isinstance(error, cc.CORTES):  # antes que IMAP4.error: abort hereda de él
        return f"No se puede conectar con {servidor}. Comprueba que tienes internet."
    if cc.LIMITE.search(str(error)):
        return (f"{servidor} no admite más conexiones ahora mismo. Cierra otros programas "
                "de correo y prueba en unos minutos.")
    return f"El usuario o la contraseña no son correctos para {servidor}."


def clave_mala(error):
    return (isinstance(error, imaplib.IMAP4.error) and not isinstance(error, cc.CORTES)
            and not cc.LIMITE.search(str(error)))


def carpeta_legible(nombre):
    return re.sub(r"^INBOX[./]", "", re.sub(r"(?i)^INBOX$", "Entrada", nombre))


def clave_guardada(buzon, memoria):
    return memoria.get(buzon["id"]) or almacen.leer(buzon["servidor"], buzon["usuario"])


def ruta_larga(ruta):
    """Windows corta a los 260 caracteres salvo con este prefijo."""
    texto = os.path.abspath(ruta)
    if len(texto) < 150 or texto.startswith("\\\\"):
        return Path(ruta)
    return Path("\\\\?\\" + texto)


def abrir_sesion(buzon, clave, conexion):
    try:
        return cc.Buzon(buzon["servidor"], buzon["puerto"], buzon["usuario"], clave, conexion)
    except UnicodeEncodeError:
        raise Aviso("La contraseña tiene letras que el servidor no admite (ñ, acentos).") from None
    except (imaplib.IMAP4.error, *cc.CORTES) as error:
        log.info("no se puede entrar en %s", buzon["servidor"], exc_info=True)
        tipo = ClaveRechazada if clave_mala(error) else Aviso
        raise tipo(motivo(error, buzon["servidor"])) from None


OCUPADO = "Se está copiando ahora mismo. Espera a que termine."


def libre(ident):
    try:
        with bz.bloqueo(ident):
            return True
    except bz.Ocupado:
        return False


def guardados(buzon):
    """Cuántos correos tenía la última copia buena; uno que falle después no lo borra."""
    ultima = buzon.get("ultima") or {}
    return buzon.get("correos_correctos", ultima.get("correos") if ultima.get("estado") == "bien" else None)


def hacer_copia(ident, clave, conexion=cc.conectar, progreso=None, parar=None):
    """Copia y verifica un buzón, y anota el resultado. Devuelve el resultado."""
    buzon = bz.buscar(ident)
    carpeta = ruta_larga(bz.carpeta_de(buzon))
    resultado = {"estado": "fallo", "correos": 0, "bytes": 0, "problemas": [], "faltan": 0}
    try:
        with bz.bloqueo(ident):
            # si el proceso muere a medias, Inicio no debe seguir diciendo "correcta"
            bz.actualizar(ident, correos_correctos=guardados(buzon),
                          ultima={**resultado, "estado": "interrumpida",
                                         "fecha": datetime.now().isoformat(timespec="seconds")})
            sesion = abrir_sesion(buzon, clave, conexion)
            if buzon["recordar"] and not almacen.leer(buzon["servidor"], buzon["usuario"]):
                almacen.guardar(buzon["servidor"], buzon["usuario"], clave)
            try:
                try:
                    carpeta.mkdir(parents=True, exist_ok=True)
                except OSError:
                    raise cc.ErrorDisco("No se puede escribir en la carpeta de destino. "
                                        "¿Está conectado el disco?") from None
                if shutil.disk_usage(carpeta).free < MARGEN_DISCO:
                    raise Aviso("No queda sitio en el disco de destino.")
                resumen = cc.copiar_buzon(sesion, carpeta, aviso=lambda t: None,
                                          progreso=progreso, parar=parar)
            finally:
                sesion.cerrar()
            if progreso:
                progreso({"comprobando": True})
            _, octetos, problemas = cc.verificar(carpeta, parar=parar)
            filas = resumen["carpetas"]
            resultado.update(
                correos=sum(f["copiados"] for f in filas), bytes=octetos,
                faltan=sum(f["en_servidor"] - f["copiados"] for f in filas),
                perdidos=resumen["perdidos"],
                problemas=[f"{carpeta_legible(f['carpeta'])}: no se pudo copiar entera"
                           + (" (el antivirus ha bloqueado algún correo)" if f.get("bloqueados") else "")
                           for f in filas
                           if "error" in f or f["copiados"] < f["en_servidor"]] or problemas[:20],
                estado="bien" if resumen["completo"] and not problemas else "problemas")
            for f in filas:
                if "error" in f or f["fallos"]:
                    log.warning("carpeta %s: %s fallos, %s", f["carpeta"], f["fallos"], f.get("error"))
    except bz.Ocupado as error:
        raise Aviso(str(error)) from None
    except cc.Cancelado:
        resultado.update(estado="cancelada", problemas=["Has parado la copia."])
    except ClaveRechazada as error:
        resultado.update(problemas=[str(error)], clave_mal=True)
    except Aviso as error:
        resultado["problemas"] = [str(error)]
    except cc.ErrorDisco:
        log.exception("disco")
        resultado["problemas"] = ["No se puede escribir en la carpeta de la copia. "
                                  "Comprueba que el disco está conectado y tiene sitio."]
    except (OSError, RuntimeError, imaplib.IMAP4.error, EOFError):
        log.exception("copia")
        resultado["problemas"] = ["El servidor ha fallado a mitad. Vuelve a intentarlo."]
    ahora = datetime.now().isoformat(timespec="seconds")
    cambios = {"ultima": {**resultado, "fecha": ahora}}
    if resultado["estado"] == "bien":
        cambios["ultima_correcta"] = ahora
        cambios["correos_correctos"] = resultado["correos"]
    bz.actualizar(ident, **cambios)
    return resultado


class Api:
    """Los métodos públicos se llaman desde JavaScript (window.pywebview.api)."""

    def __init__(self, conexion=cc.conectar, mx=bz.consultar_mx, programar=tareas.programar,
                 existe=tareas.existe, ip=bz.direccion):
        self._conexion, self._mx, self._programar = conexion, mx, programar
        self._existe, self._ip = existe, ip
        self._claves = {}  # contraseñas no guardadas, solo mientras la app esté abierta
        self._trabajo = {"activo": False}
        self._parar = threading.Event()
        self._cerrojo = threading.Lock()
        self._ventana = None
        self._plan = None

    def _reprogramar(self):
        """Al abrir: si reinstalar borró las tareas, las copias automáticas vuelven."""
        for b in bz.cargar():
            if b.get("repetir") in bz.PERIODOS:
                try:
                    if not self._existe(b["id"]):
                        self._programar(b["id"], b["repetir"], b["hora"])
                except (OSError, RuntimeError):
                    log.warning("no se ha podido volver a programar", exc_info=True)

    # --- consultas -----------------------------------------------------------
    def inicio(self):
        lista = []
        for b in bz.cargar():
            try:
                falta = (bool(b.get("ultima_correcta"))
                         and not (bz.carpeta_de(b) / "resumen.json").is_file())
            except OSError:  # sin permiso o disco que no responde
                falta = True
            lista.append({**b, "atrasado": bz.atrasado(b),
                          "carpeta": str(bz.carpeta_de(b)),
                          "tiene_clave": bool(clave_guardada(b, self._claves)),
                          "guardados": guardados(b), "copiando": not libre(b["id"]),
                          "falta": falta})
        return {"buzones": lista, "destino": bz.destino_por_defecto(), "ayuda": AYUDA,
                "version": VERSION}

    def en_la_nube(self, ruta):
        return bz.en_la_nube(str(ruta))

    def abrir_registro(self):
        if not registro.ruta().is_file():
            return {"error": "Todavía no hay nada anotado."}
        os.startfile(registro.ruta().parent)
        return {}

    def detectar(self, correo):
        return bz.tipo_de(str(correo), self._mx)

    def estado_trabajo(self):
        return dict(self._trabajo)

    # --- alta y ajustes ------------------------------------------------------
    def alta(self, datos):
        try:
            return self._alta(datos)
        except Aviso as error:
            return {"error": str(error), "avanzado": True}
        except (OSError, RuntimeError, cc.ErrorDisco) as error:
            return {"error": str(error)}

    def _alta(self, datos):
        correo = str(datos.get("correo", "")).strip().lower()
        if not bz.CORREO.match(correo):
            return {"error": "Escribe una dirección de correo completa.",
                    "campo": "correo"}
        if any(b["correo"] == correo for b in bz.cargar()):
            return {"error": "Ese buzón ya está en la lista.", "campo": "correo"}
        tipo = bz.tipo_de(correo, self._mx)
        servidor = str(datos.get("servidor", "")).strip()
        if tipo == "microsoft" and not servidor:
            return {"error": "Las cuentas de Microsoft (Outlook, Hotmail, Microsoft 365) "
                             "todavía no se pueden copiar.", "campo": "correo"}
        clave = str(datos.get("clave", ""))
        if tipo == "google":
            clave = clave.replace(" ", "")  # Google la enseña en grupos de cuatro
        if not clave:
            return {"error": "Escribe la contraseña.", "campo": "clave"}
        if servidor and not bz.SERVIDOR.match(servidor):
            return {"error": "El servidor es solo el nombre, como mail.tuempresa.com.",
                    "avanzado": True, "campo": "servidor"}
        puerto = str(datos.get("puerto") or bz.PUERTO)
        if not puerto.isdigit() or not 0 < int(puerto) < 65536:
            return {"error": "El puerto IMAP es un número. Lo normal es 993.",
                    "avanzado": True, "campo": "puerto"}
        repetir = datos.get("repetir") if datos.get("repetir") in bz.PERIODOS else "no"
        hora = str(datos.get("hora") or "09:00")
        if not HORA.match(hora):
            return {"error": "La hora no es válida.", "avanzado": True, "campo": "hora"}
        recordar = bool(datos.get("recordar"))
        if repetir != "no" and not recordar:
            return {"error": "Para repetir la copia sola hay que recordar la contraseña.",
                    "avanzado": True, "campo": "recordar"}
        destino = str(datos.get("destino") or bz.destino_por_defecto())
        if not Path(destino).is_absolute():
            return {"error": "Elige una carpeta para guardar la copia.", "campo": "destino"}
        usuario = str(datos.get("usuario", "")).strip() or correo

        fallos = {}  # servidor -> excepción
        for candidato in bz.candidatos(correo, tipo, servidor, self._ip):
            try:
                sesion = cc.Buzon(candidato, int(puerto), usuario, clave, self._conexion)
            except (imaplib.IMAP4.error, *cc.CORTES, UnicodeError) as error:
                log.info("alta: no se puede entrar en %s", candidato, exc_info=True)
                fallos[candidato] = error
                continue
            sesion.cerrar()
            break
        else:
            return self._fallo_de_alta(fallos, tipo, servidor)

        buzon = {"id": bz.nuevo_id(), "correo": correo, "usuario": usuario, "tipo": tipo,
                 "servidor": candidato, "puerto": int(puerto), "destino": destino,
                 "repetir": repetir, "hora": hora, "recordar": recordar,
                 "creado": datetime.now().isoformat(timespec="seconds"), "ultima": None}
        if recordar:
            almacen.guardar(candidato, usuario, clave)
        else:
            self._claves[buzon["id"]] = clave
        if not bz.anadir(buzon):
            return {"error": "Ese buzón ya está en la lista.", "campo": "correo"}
        if repetir != "no":
            try:
                self._programar(buzon["id"], repetir, hora)
            except (OSError, RuntimeError) as error:
                bz.actualizar(buzon["id"], repetir="no")
                return {"id": buzon["id"], "aviso": str(error)}
        return {"id": buzon["id"]}

    def _fallo_de_alta(self, fallos, tipo, escrito):
        rechazan = [s for s, e in fallos.items() if clave_mala(e)]
        avanzado = tipo != "google"
        if rechazan and tipo == "google":
            return {"error": "Google no acepta el usuario o la contraseña. Usa la contraseña "
                             "de aplicación.", "campo": "clave"}
        if rechazan:
            return {"error": motivo(fallos[rechazan[-1]], rechazan[-1]), "campo": "clave"}
        if escrito:
            return {"error": motivo(fallos[escrito], escrito), "campo": "servidor",
                    "avanzado": True}
        # lo más útil: un certificado, un límite o un puerto dicen más que "no existe"
        for servidor, error in fallos.items():
            if not isinstance(error, (OSError, EOFError, UnicodeError)) or isinstance(error, ssl.SSLError):
                return {"error": motivo(error, servidor), "avanzado": avanzado}
        if isinstance(fallos.get(bz.SERVIDOR_THEBITS, fallos.get("imap.gmail.com")), OSError):
            # ni el nuestro, que siempre está: el problema es la conexión
            return {"error": SIN_INTERNET, "avanzado": avanzado}
        return {"error": "Servidor no encontrado para tu correo. Escríbelo aquí abajo.",
                "campo": "servidor", "avanzado": avanzado}

    def ajustes(self, ident, datos):
        buzon = bz.buscar(ident)
        if not buzon:
            return {"error": "Ese buzón ya no está."}
        repetir = datos.get("repetir") if datos.get("repetir") in bz.PERIODOS else "no"
        hora = str(datos.get("hora") or "09:00")
        if not HORA.match(hora):
            return {"error": "La hora no es válida."}
        clave = str(datos.get("clave", ""))
        if buzon["tipo"] == "google":
            clave = clave.replace(" ", "")
        recordar = bool(datos.get("recordar"))
        try:
            if clave:
                abrir_sesion(buzon, clave, self._conexion).cerrar()
            else:
                clave = clave_guardada(buzon, self._claves)
            if repetir != "no" and not (recordar and clave):
                return {"error": "Para repetir la copia sola hay que recordar la contraseña."}
            self._programar(ident, repetir, hora)
            if recordar and clave:
                almacen.guardar(buzon["servidor"], buzon["usuario"], clave)
                self._claves.pop(ident, None)  # la nueva manda
            else:
                self._olvidar_clave(buzon)
                if clave:
                    self._claves[ident] = clave
        except (Aviso, OSError, RuntimeError) as error:
            return {"error": str(error)}
        cambios = {"repetir": repetir, "hora": hora, "recordar": recordar}
        if repetir != buzon["repetir"]:
            cambios["programado_desde"] = datetime.now().isoformat(timespec="seconds")
        bz.actualizar(ident, **cambios)
        return {}

    def _olvidar_clave(self, buzon):
        """Solo si ningún otro buzón usa la misma."""
        if not any(b["id"] != buzon["id"] and b["servidor"] == buzon["servidor"]
                   and b["usuario"] == buzon["usuario"] for b in bz.cargar()):
            almacen.borrar(buzon["servidor"], buzon["usuario"])

    def quitar(self, ident):
        """Quita el buzón, su contraseña y su tarea. Los archivos se quedan."""
        buzon = bz.buscar(ident)
        if not buzon:
            return {}
        if self._trabajo.get("activo") and self._trabajo.get("id") == ident:
            return {"error": "Espera a que termine la copia."}
        try:  # una copia programada en marcha volvería a guardar la contraseña
            with bz.bloqueo(ident):
                self._programar(ident, "no", "")
                self._olvidar_clave(buzon)
                self._claves.pop(ident, None)
                bz.eliminar(ident)
        except bz.Ocupado:
            return {"error": OCUPADO}
        return {}

    # --- copiar y restaurar --------------------------------------------------
    def _lanzar(self, datos, funcion):
        with self._cerrojo:
            if self._trabajo.get("activo"):
                return {"error": "Ya hay un trabajo en marcha."}
            self._parar.clear()
            self._trabajo = {"activo": True, "hechos": 0, "total": 0, "carpeta": "", **datos}

        def trabajo():
            try:
                resultado = funcion(lambda paso: self._trabajo.update(paso), self._parar.is_set)
            except Exception:  # que la ventana no se quede esperando
                log.exception("trabajo")
                resultado = {"estado": "fallo", "problemas": [
                    "Algo ha fallado. Vuelve a intentarlo; si se repite, escríbenos a " + AYUDA + "."]}
            self._trabajo.update(activo=False, resultado=resultado)

        threading.Thread(target=trabajo, daemon=True).start()
        return {}

    def copiar(self, ident, clave=""):
        buzon = bz.buscar(ident)
        if not buzon:
            return {"error": "Ese buzón ya no está."}
        clave = str(clave) or clave_guardada(buzon, self._claves)
        if not clave:
            return {"falta_clave": True}
        if not libre(ident):
            return {"error": OCUPADO}
        if not buzon["recordar"]:
            self._claves[ident] = clave
        def funcion(progreso, parar):
            resultado = hacer_copia(ident, clave, self._conexion, progreso, parar)
            if resultado.get("clave_mal"):
                self._claves.pop(ident, None)  # que la vuelva a preguntar
            return resultado

        return self._lanzar({"tipo": "copia", "id": ident, "correo": buzon["correo"]}, funcion)

    def copiar_todos(self):
        """Un buzón detrás de otro; los que no tienen contraseña se dicen al final."""
        con, sin = [], []
        for buzon in bz.cargar():
            clave = clave_guardada(buzon, self._claves)
            (con if clave else sin).append((buzon, clave))
        if not con:
            return {"error": "Ningún buzón tiene la contraseña guardada."}

        def funcion(progreso, parar):
            hechos = []
            for n, (buzon, clave) in enumerate(con, 1):
                if parar():
                    break
                progreso({"correo": f"{buzon['correo']} ({n} de {len(con)})", "hechos": 0,
                          "total": 0, "carpeta": "", "comprobando": False})
                try:
                    r = hacer_copia(buzon["id"], clave, self._conexion, progreso, parar)
                except Aviso as error:
                    r = {"estado": "fallo", "correos": 0, "problemas": [str(error)]}
                hechos.append({"id": buzon["id"], "correo": buzon["correo"], "estado": r["estado"],
                               "correos": r["correos"], "problema": (r["problemas"] or [""])[0]})
            bien = len(hechos) == len(con) and not sin and all(h["estado"] == "bien" for h in hechos)
            return {"estado": "cancelada" if parar() else "bien" if bien else "problemas",
                    "buzones": hechos, "sin_clave": [b["correo"] for b, _ in sin]}

        return self._lanzar({"tipo": "todos", "correo": ""}, funcion)

    def cancelar(self):
        self._parar.set()
        return {}

    def comprobar(self, ident):
        """Vuelve a leer todos los archivos de la copia, sin conectarse."""
        buzon = bz.buscar(ident)
        if not buzon:
            return {"error": "Ese buzón ya no está."}
        carpeta = ruta_larga(bz.carpeta_de(buzon))
        if not (carpeta / "resumen.json").is_file():
            return {"error": "La carpeta no está. ¿Está conectado el disco?"}
        if not libre(ident):
            return {"error": OCUPADO}

        def funcion(progreso, parar):
            progreso({"comprobando": True})
            try:
                with bz.bloqueo(ident):
                    total, octetos, problemas = cc.verificar(carpeta, completa=True, parar=parar)
                    if problemas:
                        self._anotar_dano(ident, carpeta, total, problemas[:20])
            except cc.Cancelado:
                return {"estado": "cancelada", "correos": 0, "problemas": []}
            return {"estado": "problemas" if problemas else "bien", "correos": total,
                    "bytes": octetos, "problemas": problemas[:20]}

        return self._lanzar({"tipo": "comprobacion", "id": ident, "correo": buzon["correo"]},
                            funcion)

    def _anotar_dano(self, ident, carpeta, total, problemas):
        """Inicio deja de decir que está todo, y la próxima copia relee y repara."""
        try:
            ruta = carpeta / "resumen.json"
            resumen = json.loads(ruta.read_text(encoding="utf-8"))
            cc.escribir_json(ruta, {**resumen, "completo": False})
        except (OSError, ValueError, TypeError, cc.ErrorDisco):
            log.warning("no se puede anotar en la copia", exc_info=True)
        bz.actualizar(ident, ultima={
            "estado": "problemas", "correos": total, "problemas": problemas,
            "fecha": datetime.now().isoformat(timespec="seconds")})

    def mirar_copia(self, carpeta):
        """Cuántos correos hay en una carpeta de copia."""
        ruta = ruta_larga(str(carpeta))
        metas = sorted(ruta.glob("*/carpeta.json")) if str(carpeta) else []
        if not metas and str(carpeta):
            # han elegido la carpeta que contiene las copias
            try:
                dentro = [p for p in sorted(Path(str(carpeta)).iterdir())
                          if p.is_dir() and any(ruta_larga(p).glob("*/carpeta.json"))]
            except OSError:
                dentro = []
            if len(dentro) == 1:
                return self.mirar_copia(str(dentro[0]))
            if dentro:
                return {"error": "Ahí dentro hay varias copias. Elige la carpeta con tu dirección: "
                                 + ", ".join(p.name for p in dentro[:5]) + "."}
        if not metas:
            return {"error": "En esa carpeta no hay ninguna copia."}
        ultima = cc.carpetas_de_la_ultima(ruta, metas)
        hay_ultima = any((m.parent / "presentes.json").exists() for m in metas)
        return {"carpeta": str(carpeta), "correo": ruta.name, "hay_ultima": hay_ultima,
                "ultima": sum(len(cc.fichas_a_restaurar(m.parent, True))
                              for m in metas if m.parent.name in ultima),
                "todo": sum(len(cc.fichas_a_restaurar(m.parent, False)) for m in metas)}

    def restaurar(self, datos):
        origen = Path(str(datos.get("carpeta", "")))
        correo = str(datos.get("correo", "")).strip().lower()
        if not bz.CORREO.match(correo):
            return {"error": "Escribe el correo de destino completo."}
        if "error" in self.mirar_copia(origen):
            return {"error": "En esa carpeta no hay ninguna copia."}
        guardado = next((b for b in bz.cargar() if b["correo"] == correo), None)
        tipo = guardado["tipo"] if guardado else bz.tipo_de(correo, self._mx)
        clave = str(datos.get("clave", ""))
        if tipo == "google":
            clave = clave.replace(" ", "")
        servidor = str(datos.get("servidor", "")).strip()
        # la contraseña guardada solo viaja a su propio servidor
        if guardado and servidor in ("", guardado["servidor"]):
            clave = clave or clave_guardada(guardado, self._claves)
        if not clave:
            return {"error": "Escribe la contraseña del buzón de destino.", "campo": "clave"}
        if servidor and not bz.SERVIDOR.match(servidor):
            return {"error": "El servidor es solo el nombre, como mail.tuempresa.com."}
        puerto = guardado["puerto"] if guardado else bz.PUERTO
        usuario = guardado["usuario"] if guardado else correo
        if guardado and not servidor:
            servidores = [guardado["servidor"]]
        else:
            servidores = bz.candidatos(correo, tipo, servidor, self._ip)
        solo_ultima = datos.get("que") != "todo"
        solo = None
        if datos.get("solo"):
            solo = {}
            for elegido in datos["solo"]:
                carpeta, clave_correo = str(elegido.get("dir", "")), elegido.get("clave")
                if clave_correo is None:
                    solo[carpeta] = None
                elif solo.get(carpeta, set()) is not None:
                    solo.setdefault(carpeta, set()).add(str(clave_correo))

        def funcion(progreso, parar):
            sesion, ultimo = None, "No se puede conectar con el buzón de destino."
            rechazada = False
            for candidato in servidores:
                try:
                    sesion = abrir_sesion({"servidor": candidato, "puerto": puerto,
                                           "usuario": usuario}, clave, self._conexion)
                    break
                except UnicodeError:
                    continue
                except Aviso as error:
                    # la contraseña rechazada dice más que "no se puede conectar"
                    if isinstance(error, ClaveRechazada) or not rechazada:
                        ultimo = str(error)
                        rechazada = rechazada or isinstance(error, ClaveRechazada)
            if not sesion:
                return {"estado": "fallo", "problemas": [ultimo]}
            avisos = []
            destino = "destino-" + hashlib.sha1(correo.encode()).hexdigest()[:12]
            try:
                with bz.bloqueo(destino):
                    subidos, omitidos, fallos = cc.restaurar_buzon(
                        sesion, ruta_larga(origen), aviso=avisos.append, solo_ultima=solo_ultima,
                        progreso=progreso, parar=parar, solo=solo)
            except bz.Ocupado:
                return {"estado": "fallo", "problemas": ["Ya se está restaurando en ese buzón."]}
            except cc.Cancelado:
                return {"estado": "cancelada", "problemas": ["Has parado la restauración."]}
            finally:
                sesion.cerrar()
            return {"estado": "problemas" if fallos else "bien", "subidos": subidos,
                    "omitidos": omitidos, "fallos": fallos,
                    "problemas": [carpeta_legible(a.strip()) for a in avisos
                                  if not a.endswith("hecho")]}

        return self._lanzar({"tipo": "restauracion", "correo": correo}, funcion)

    # --- dentro de la copia --------------------------------------------------
    def carpetas_limpieza(self, ident):
        b = bz.buscar(ident)
        if not b:
            return {"error": "Buzón desconocido."}
        try:
            raiz = ruta_larga(bz.carpeta_de(b))
            datos = json.loads((raiz / "resumen.json").read_text("utf-8"))
            if datos["completo"]:
                return {"lista": [{"id": f["directorio"], "nombre": f["carpeta"]}
                                  for f in datos["carpetas"]]}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {"error": "Haz una copia completa antes de limpiar."}

    def limpiar(self, ident, filtros=None, token="", clave=""):
        b = bz.buscar(ident)
        if not b:
            return {"error": "Buzón desconocido."}
        raiz = ruta_larga(bz.carpeta_de(b))
        identidad = (ident, b["servidor"], b["puerto"], b["usuario"], str(raiz))
        clave = clave or clave_guardada(b, self._claves)
        if not clave:
            return {"falta_clave": True}

        def funcion(progreso, parar):
            anterior, self._plan = self._plan, None
            resultado = {"borrados": 0, "pendientes": 0}
            try:
                if token:
                    if (not anterior or anterior[:2] != (identidad, token)
                            or time.monotonic() > anterior[2]):
                        raise limpieza.Riesgo("Repite la vista previa. La autorización ha caducado.")
                    progreso({"total": sum(len(e) for _, e in anterior[3].values())})
                with bz.bloqueo(ident):
                    sesion = abrir_sesion(b, clave, self._conexion)
                    try:
                        if token:
                            limpieza.ejecutar(sesion, raiz, anterior[3], resultado, progreso, parar)
                        else:
                            plan, filas = limpieza.candidatas(sesion, raiz, filtros, progreso, parar)
                            llave = secrets.token_hex(16)
                            self._plan = (identidad, llave, time.monotonic() + 900, plan)
                            resultado.update(filas=filas, token=llave)
                            if not b["recordar"]:
                                self._claves[ident] = clave
                    finally:
                        sesion.cerrar()
            except (limpieza.Riesgo, Aviso, bz.Ocupado) as error:
                resultado["error"] = str(error)
            except Exception:
                log.exception("limpieza")
                resultado["error"] = "Se interrumpió la operación. Revisa la conexión y la copia."
            return resultado

        return self._lanzar({"tipo": "borrado" if token else "revision", "id": ident,
                             "correo": b["correo"]}, funcion)


    def buscar(self, datos):
        origen = ruta_larga(str(datos.get("carpeta", "")))
        if not str(datos.get("carpeta", "")) or not any(origen.glob("*/carpeta.json")):
            return {"error": "La carpeta no está. ¿Está conectado el disco?"}
        return buscar.buscar(origen, str(datos.get("texto", "")), str(datos.get("dir", "")),
                             bool(datos.get("borrados")))

    def ver(self, datos):
        try:
            correo = buscar.leer(ruta_larga(str(datos.get("carpeta", ""))),
                                 str(datos.get("dir", "")), str(datos.get("clave", "")))
        except OSError:
            correo = None
        return correo or {"error": "Ese correo ya no está en la copia."}

    def abrir_correo(self, datos):
        ruta = buscar.archivo(ruta_larga(str(datos.get("carpeta", ""))),
                              str(datos.get("dir", "")), str(datos.get("clave", "")))
        if not ruta:
            return {"error": "Ese correo ya no está en la copia."}
        try:
            os.startfile(ruta)
        except OSError:
            return {"error": "No hay ningún programa para abrir archivos .eml."}
        return {}

    # --- Windows -------------------------------------------------------------
    def elegir_carpeta(self, actual=""):
        if not self._ventana:
            return ""
        import webview
        elegida = self._ventana.create_file_dialog(webview.FileDialog.FOLDER, directory=str(actual))
        return elegida[0] if elegida else ""

    def abrir_carpeta(self, ident):
        buzon = bz.buscar(ident)
        carpeta = buzon and bz.carpeta_de(buzon)
        if not carpeta or not carpeta.is_dir():
            return {"error": "La carpeta no está. ¿Está conectado el disco?"}
        os.startfile(carpeta)
        return {}

    def enviar_opinion(self, texto):
        """Abre el programa de correo con el mensaje escrito. No se envía nada solo."""
        texto = str(texto).strip()[:1500]
        if not texto:
            return {"error": "Escribe algo antes de enviarlo."}
        webbrowser.open(f"mailto:{AYUDA}?subject="
                        + urllib.parse.quote(f"Opinión sobre Copia de correo {VERSION}")
                        + "&body=" + urllib.parse.quote(texto))
        return {}

    def abrir_enlace(self, url):
        if url in ENLACES:
            webbrowser.open(url)
        return {}
