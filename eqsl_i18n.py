"""Small dependency-free translation layer for the Tk GUI.

English source strings double as keys; unsupported strings fall back to English.
Core log messages intentionally remain in English so CLI output stays stable.
"""

from __future__ import annotations

import os

SUPPORTED_LANGUAGES = ("en", "es")
_LANGUAGE_LABELS = {"auto": "Auto", "en": "English", "es": "Español"}

_ES = {
    "Auto": "Automático",
    "English": "Inglés",
    "Español": "Español",
    "Language:": "Idioma:",
    "Restart the application to apply the language change.": (
        "Reinicia la aplicación para aplicar el cambio de idioma."
    ),
    "Keyboard shortcuts": "Atajos de teclado",
    "Ctrl+Return: start download\nCtrl+S: save log\nEscape: cancel\nCtrl+Q: quit\nF1: this help": (
        "Ctrl+Return: iniciar descarga\nCtrl+S: guardar registro\n"
        "Escape: cancelar\nCtrl+Q: salir\nF1: esta ayuda"
    ),
    "Download your eQSL.cc QSL cards as images": (
        "Descarga tus tarjetas QSL de eQSL.cc como imágenes"
    ),
    "eQSL credentials": "Credenciales de eQSL",
    "Callsign:": "Indicativo:",
    "Password:": "Contraseña:",
    "Show": "Mostrar",
    "QTH (optional):": "QTH (opcional):",
    "QSO date range": "Rango de fechas de QSO",
    "Full year": "Año completo",
    "From:": "Desde:",
    "To:": "Hasta:",
    "Date format: YYYY-MM-DD": "Formato: AAAA-MM-DD",
    "Destination folder": "Carpeta de destino",
    "Choose…": "Elegir…",
    "Open": "Abrir",
    "Download options": "Opciones de descarga",
    "Force re-download (ignore valid files)": "Forzar re-descarga (ignorar archivos válidos)",
    "Only missing (leave corrupt files untouched)": "Solo faltantes (no tocar archivos corruptos)",
    "Preview only (no download or rename)": "Solo vista previa (sin descargar ni renombrar)",
    "Download cards": "Descargar tarjetas",
    "Validate folder": "Validar carpeta",
    "Normalize extensions": "Normalizar extensiones",
    "Stop": "Detener",
    "Save log…": "Guardar registro…",
    "Quit": "Salir",
    "Ready.": "Listo.",
    "Log": "Registro",
    "Save log": "Guardar registro",
    "Text files": "Archivos de texto",
    "All files": "Todos los archivos",
    "Log saved to {path}": "Registro guardado en {path}",
    "Could not save the log:\n{error}": "No se pudo guardar el registro:\n{error}",
    "Choose destination folder": "Elegir carpeta de destino",
    "The folder does not exist:\n{dest}": "La carpeta no existe:\n{dest}",
    "Could not open the folder:\n{dest}": "No se pudo abrir la carpeta:\n{dest}",
    "Enter a valid 4-digit year.": "Ingresa un año válido de 4 dígitos.",
    "Enter a year between 1900 and 2100.": "Ingresa un año entre 1900 y 2100.",
    "Invalid dates. Use the YYYY-MM-DD format.": "Fechas inválidas. Usa el formato AAAA-MM-DD.",
    "Enter dates between 1900 and 2100.": "Ingresa fechas entre 1900 y 2100.",
    "'To' must be on or after 'From'.": "'Hasta' debe ser igual o posterior a 'Desde'.",
    "Enter your callsign.": "Ingresa tu indicativo.",
    "Enter your password.": "Ingresa tu contraseña.",
    "Could not create the folder:\n{error}": "No se pudo crear la carpeta:\n{error}",
    "=== Download{mode} {start} .. {end} -> {dest} ===": (
        "=== Descarga{mode} {start} .. {end} -> {dest} ==="
    ),
    " preview": " (vista previa)",
    "=== Local validation {start} .. {end} -> {dest} ===": (
        "=== Validación local {start} .. {end} -> {dest} ==="
    ),
    "Rename card files whose extension does not match their content?\n\nFolder:\n{dest}": (
        "¿Renombrar las tarjetas cuya extensión no coincide con su contenido?\n\nCarpeta:\n{dest}"
    ),
    " (preview)": " (vista previa)",
    "=== Normalize extensions{mode} -> {dest} ===": (
        "=== Normalizar extensiones{mode} -> {dest} ==="
    ),
    "Cancelling…": "Cancelando…",
    "Cancellation requested (stops after the current step).": (
        "Cancelación solicitada (se detiene después del paso actual)."
    ),
    "Unexpected error: {message}": "Error inesperado: {message}",
    "image files in range: {count}": "archivos de imagen en el rango: {count}",
    "Validation: no files to check in the selected range.": (
        "Validación: no hay archivos para revisar en el rango seleccionado."
    ),
    "Validation cancelled — checked={checked} of {total}": (
        "Validación cancelada — revisados={checked} de {total}"
    ),
    "  CORRUPT: {name}": "  CORRUPTO: {name}",
    "  EXTENSION: {name} -> {want} (use --normalize-extensions)": (
        "  EXTENSIÓN: {name} -> {want} (usa --normalize-extensions)"
    ),
    "Validation finished — ok={ok} corrupt={corrupt} total={total}": (
        "Validación finalizada — ok={ok} corruptos={corrupt} total={total}"
    ),
    "Validation error: {message}": "Error de validación: {message}",
    "Previewing image extensions…": "Previsualizando extensiones de imagen…",
    "Normalizing image extensions…": "Normalizando extensiones de imagen…",
    "Normalization cancelled — checked={checked} renamed={renamed}": (
        "Normalización cancelada — revisados={checked} renombrados={renamed}"
    ),
    "Preview finished — would_rename={would_rename} conflicts={conflicts} errors={errors}": (
        "Vista previa finalizada — a_renombrar={would_rename} conflictos={conflicts} "
        "errores={errors}"
    ),
    "Normalization finished — renamed={renamed} conflicts={conflicts} errors={errors}": (
        "Normalización finalizada — renombrados={renamed} conflictos={conflicts} errores={errors}"
    ),
    "Normalization error: {message}": "Error de normalización: {message}",
    "Cancelled — downloaded={downloaded} of {total} (pending={pending}, failed={failed})": (
        "Cancelado — descargadas={downloaded} de {total} (pendientes={pending}, fallidas={failed})"
    ),
    "No QSOs in the selected range.": "No hay QSOs en el rango seleccionado.",
    "Preview finished — pending={pending} total={total}": (
        "Vista previa finalizada — pendientes={pending} total={total}"
    ),
    "Nothing pending: everything is downloaded and valid.": (
        "Nada pendiente: todo está descargado y válido."
    ),
    "Download finished — new={downloaded} valid={skipped} failed={failed} total={total}": (
        "Descarga finalizada — nuevas={downloaded} válidas={skipped} "
        "fallidas={failed} total={total}"
    ),
    "No QSOs found for the selected date range.": (
        "No se encontraron QSOs para el rango de fechas seleccionado."
    ),
    "ERROR: {message}": "ERROR: {message}",
    "Error.": "Error.",
    "Warning: could not save preferences.": "Advertencia: no se pudieron guardar las preferencias.",
    "A task is running. Cancel and quit?": "Hay una tarea en ejecución. ¿Cancelar y salir?",
    "Cancelling — waiting for the current step to finish…": (
        "Cancelando — esperando que termine el paso actual…"
    ),
    "This build is GUI-only. Run the application without arguments.": (
        "Esta compilación es solo GUI. Ejecuta la aplicación sin argumentos."
    ),
    "Validation finished.": "Validación finalizada.",
    "Validation cancelled.": "Validación cancelada.",
    "Extension normalization finished.": "Normalización de extensiones finalizada.",
    "Extension normalization cancelled.": "Normalización de extensiones cancelada.",
    "Extension normalization preview (nothing was renamed).": (
        "Vista previa de normalización (no se renombró nada)."
    ),
    "{title}\n\nValid: {ok}\nCorrupt: {corrupt}\nTotal: {total}\n\nFolder:\n{dest}": (
        "{title}\n\nVálidos: {ok}\nCorruptos: {corrupt}\nTotal: {total}\n\nCarpeta:\n{dest}"
    ),
    "{title}\n\nChecked: {checked}\nRenamed: {renamed}\nWould rename: {would_rename}\n"
    "Already OK: {ok}\nConflicts: {conflicts}\nUnsupported: {unsupported}\n"
    "Invalid: {invalid}\nUnreadable: {unreadable}\nErrors: {errors}\n\nFolder:\n{dest}": (
        "{title}\n\nRevisados: {checked}\nRenombrados: {renamed}\n"
        "A renombrar: {would_rename}\nYa OK: {ok}\nConflictos: {conflicts}\n"
        "No soportados: {unsupported}\nInválidos: {invalid}\n"
        "Ilegibles: {unreadable}\nErrores: {errors}\n\nCarpeta:\n{dest}"
    ),
    "No QSOs were found for the selected date range.\n\nFolder:\n{dest}": (
        "No se encontraron QSOs para el rango de fechas seleccionado.\n\nCarpeta:\n{dest}"
    ),
    "\n\nFailure list error:\n{error}": "\n\nError de la lista de fallos:\n{error}",
    "\n\nFailure list:\n{path}": "\n\nLista de fallos:\n{path}",
    "Download preview (nothing was downloaded).\n\nPending: {pending}\n"
    "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
    "Total unique: {total}\n\nFolder:\n{dest}": (
        "Vista previa de descarga (no se descargó nada).\n\nPendientes: {pending}\n"
        "Omitidas (ya válidas): {skipped}\nCorruptas encontradas: {corrupt}\n"
        "Total único: {total}\n\nCarpeta:\n{dest}"
    ),
    "Download cancelled.\n\nDownloaded: {downloaded}\nPending: {pending}\n"
    "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
    "Failed: {failed}\nTotal unique: {total}\n\nFolder:\n{dest}{failure_note}": (
        "Descarga cancelada.\n\nDescargadas: {downloaded}\nPendientes: {pending}\n"
        "Omitidas (ya válidas): {skipped}\nCorruptas encontradas: {corrupt}\n"
        "Fallidas: {failed}\nTotal único: {total}\n\nCarpeta:\n{dest}{failure_note}"
    ),
    "Download finished.\n\nDownloaded: {downloaded}\n"
    "Skipped (already valid): {skipped}\nCorrupt found: {corrupt}\n"
    "Failed: {failed}\nTotal unique: {total}\n\nFolder:\n{dest}{failure_note}": (
        "Descarga finalizada.\n\nDescargadas: {downloaded}\n"
        "Omitidas (ya válidas): {skipped}\nCorruptas encontradas: {corrupt}\n"
        "Fallidas: {failed}\nTotal único: {total}\n\nCarpeta:\n{dest}{failure_note}"
    ),
}


def resolve_language(preference: str | None) -> str:
    """Resolve an explicit preference or auto-detect Spanish from the locale."""
    if preference in SUPPORTED_LANGUAGES:
        return preference
    locale = (
        os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    ).lower()
    return "es" if locale.startswith("es") else "en"


def language_label(preference: str | None) -> str:
    return _LANGUAGE_LABELS.get(preference or "auto", _LANGUAGE_LABELS["auto"])


def translate(text: str, language: str = "en", **kwargs) -> str:
    """Translate a GUI string; unknown keys fall back to the English source."""
    template = _ES.get(text, text) if language == "es" else text
    return template.format(**kwargs) if kwargs else template
