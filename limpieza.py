"""Limpieza manual IMAP. Nunca usar EXPUNGE global ni CLOSE."""
import hashlib
import json
from datetime import date
from email.utils import parsedate_to_datetime

import buscar
import copia_correo as cc


class Riesgo(Exception):
    pass


def comprobar(estado, datos):
    if estado != "OK":
        raise Riesgo("El servidor rechazó la operación.")
    return datos


def exigir_borrado_selectivo(m):
    capacidades = b" ".join(comprobar(*m.capability())).upper().split()
    if not {b"UIDPLUS", b"IMAP4REV2"}.intersection(capacidades):
        raise Riesgo("El servidor no permite expulsar solo los UID elegidos (UIDPLUS).")


def candidatas(sesion, raiz, filtros, progreso, parar):
    desde = date.fromisoformat(filtros.get("desde") or "0001-01-01")
    hasta = date.fromisoformat(filtros.get("hasta") or "9999-12-31")
    minimo = int(filtros.get("kb") or 0) * 1024
    if desde > hasta or minimo < 0:
        raise Riesgo("Revisa el intervalo y el tamaño mínimo.")
    textos = {k: filtros.get(k, "").strip().casefold() for k in ("de", "asunto")}
    resumen = json.loads((raiz / "resumen.json").read_text("utf-8"))
    if not resumen.get("completo"):
        raise Riesgo("Completa la copia antes de limpiar.")
    exigir_borrado_selectivo(sesion.m)
    carpetas = dict(sesion.carpetas())
    if sesion.ilegibles:
        raise Riesgo("No se pudieron identificar todas las carpetas.")
    seleccion = filtros["carpeta"]
    if seleccion != "*":
        carpetas = {n: d for n, d in carpetas.items() if cc.nombre_en_disco(n) == seleccion}
    if not carpetas:
        raise Riesgo("No se encontró la carpeta en el servidor.")
    plan, filas = {}, []
    for nombre in carpetas:
        if parar():
            raise Riesgo("Vista previa cancelada.")
        titulo = cc.utf7_imap(nombre)
        progreso({"carpeta": titulo})
        validez, uids = sesion.examinar(nombre)
        ruta = raiz / cc.nombre_en_disco(nombre)
        fila = {"nombre": titulo, "total": len(uids), "n": 0, "bytes": 0, "omitidos": 0}
        filas.append(fila)
        if not uids:
            continue
        if not validez or not (ruta / "carpeta.json").is_file():
            fila["omitidos"] = len(uids)
            continue
        meta = json.loads((ruta / "carpeta.json").read_text("utf-8"))
        if meta["nombre_imap"] != nombre:
            raise Riesgo("La carpeta local no corresponde con la del servidor.")
        indice = cc.leer_indice(ruta)
        fichas = sesion.fichas(uids)
        elegidos = {}
        for uid in uids:
            if parar():
                raise Riesgo("Vista previa cancelada.")
            clave = f"{validez}-{uid}"
            ficha, vivo = indice.get(clave), fichas.get(uid)
            if (not ficha or not ficha.get("sha256") or not vivo
                    or vivo["tamano"] != ficha["bytes"] or not vivo["fecha"]
                    or "\\deleted" in vivo["flags"].lower().split()):
                fila["omitidos"] += 1
                continue
            try:
                entrega = parsedate_to_datetime(vivo["fecha"].replace("-", " ", 2)).date()
            except (TypeError, ValueError, OverflowError):
                fila["omitidos"] += 1
                continue
            if not desde <= entrega <= hasta or vivo["tamano"] < minimo:
                continue
            archivo = ruta / f"{clave}.eml"
            if not cc.intacto(ruta, ficha, completa=True):
                fila["omitidos"] += 1
                continue
            if any(textos.values()):
                cab = buscar._cabecera(archivo)
                if any(v not in cab[k].casefold() for k, v in textos.items()):
                    continue
            elegidos[uid] = (ficha["sha256"], vivo["tamano"])
            fila["n"] += 1
            fila["bytes"] += vivo["tamano"]
        if elegidos:
            plan[nombre] = (validez, elegidos)
    return plan, filas


def ejecutar(sesion, raiz, plan, resultado, progreso, parar):
    """Solo UID aprobados. No reconectar ni repetir escrituras tras un corte."""
    m = sesion.m
    exigir_borrado_selectivo(m)
    for nombre, (validez, elegidos) in plan.items():
        titulo = cc.utf7_imap(nombre)
        progreso({"carpeta": titulo})
        ruta = raiz / cc.nombre_en_disco(nombre)
        comprobar(*m.select(cc.comillas(nombre), readonly=False))
        if not validez or sesion._validez() != validez:
            raise Riesgo(f"Cambió la identidad de {titulo}. Repite la vista previa.")
        tamanos = {uid: {"tamano": datos[1]} for uid, datos in elegidos.items()}
        for grupo in cc.lotes(list(elegidos), tamanos):
            if parar():
                raise Riesgo("Limpieza detenida.")
            tramo = ",".join(map(str, grupo))
            datos = comprobar(*m.uid("FETCH", tramo, "(UID BODY.PEEK[])"))
            mensajes = {cc.uid_de(datos, i): parte[1] for i, parte in enumerate(datos)
                        if isinstance(parte, tuple)}
            for uid in grupo:
                huella = elegidos[uid][0]
                local = ruta / f"{validez}-{uid}.eml"
                if (uid not in mensajes or hashlib.sha256(mensajes[uid]).hexdigest() != huella
                        or hashlib.sha256(local.read_bytes()).hexdigest() != huella):
                    raise Riesgo(f"Cambió un mensaje de {titulo} o su copia. Se detuvo la limpieza.")
            if parar():
                raise Riesgo("Limpieza detenida.")
            resultado["pendientes"] = len(grupo)
            comprobar(*m.uid("STORE", tramo, "+FLAGS.SILENT", r"(\Deleted)"))
            comprobar(*m.uid("EXPUNGE", tramo))
            quedan = comprobar(*m.uid("SEARCH", None, "UID", tramo))
            if quedan != [b""]:
                raise Riesgo(f"No se pudo confirmar la eliminación en {titulo}.")
            resultado["pendientes"] = 0
            resultado["borrados"] += len(grupo)
            progreso({"hechos": resultado["borrados"]})
