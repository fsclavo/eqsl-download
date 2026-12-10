# Revisión de arquitectura — eQSL Card Downloader

- **Fecha:** 2026-12-09
- **Commit revisado:** `40ee2f4`
- **Versión:** 1.8.5 (`VERSION`)
- **Alcance:** revisión estática, solo lectura. No se modificó código, configuración ni datos; no se ejecutaron tests ni builds.
- **Citas:** `core` = `eqsl_core.py`, `cli` = `eqsl_download.py`, `gui` = `eqsl_gui.py`.

> **Datos faltantes y supuestos (resumen).** No hay una especificación formal: se toma el `README.md` como spec. No hay datos de equipo, usuarios ni volumen: se asume una aplicación personal, mantenida por una sola persona. No hay cobertura ni rendimiento medidos: los conteos de tests son estáticos. El detalle está en la sección 3.

## 1. Resumen ejecutivo

- **Aplicación pequeña y bien acotada:** 2.293 líneas de producción en tres módulos, con un núcleo compartido y dos frontends. Es un tamaño en el que un monolito ordenado es la decisión correcta. [CÓDIGO]
- **La promesa funcional se cumple:** descarga de ADIF, parseo, escaneo local, validación JPEG/PNG, descarga de tarjetas, deduplicación, normalización y empaquetado están implementados y documentados. No se encontró una funcionalidad central prometida que esté ausente. [SPEC]/[CÓDIGO]
- **El núcleo está bien separado de la presentación:** `core` no importa `argparse`, `tkinter` ni los frontends; usa callbacks para log/progreso. No hay imports circulares. [CÓDIGO]
- **La deuda principal no es el dominio, sino la orquestación:** el flujo completo de descarga está implementado dos veces, una en el CLI y otra en la GUI, con divergencias reales. [CÓDIGO]
- **Hay dos reglas de negocio fuera del núcleo:** el ritmo de 11 s entre llamadas a GeteQSL y la redacción de credenciales en excepciones dependen de que cada frontend las aplique. [CÓDIGO]
- **La GUI es la pieza menos cohesionada:** `EQSLCardGUI` mezcla interfaz, preferencias, validación de fechas, ciclo de workers y flujo de descarga. [CÓDIGO]
- **La calidad de pruebas es alta para el tamaño:** 249 funciones de test, 2.953 líneas de tests, property-based tests, fault injection, mutation testing semanal y umbrales de cobertura en CI. No se midió la cobertura real. [CÓDIGO]/[FALTA INFO]
- **Veredicto:** aplicación sólida, sin necesidad de reescritura. Priorizar la unificación del flujo de descarga y pequeños arreglos de robustez; no tocar los validadores ni el empaquetado salvo verificación.

## 2. Veredicto y scorecard

**Veredicto:** monolito ordenado, no un amasijo. El núcleo es claro y testeable; la fricción está concentrada en la duplicación de la orquestación y en la clase GUI. No hay problemas críticos evidentes en el flujo normal. [INFERENCIA]

| Dimensión | Nota | Justificación breve |
|---|---:|---|
| Alineación con el propósito | 4/5 | Todas las funciones principales del README están cubiertas; hay pequeños desajustes de contrato (códigos de salida de normalize, combinaciones de flags, AppImage local 1.7.0). |
| Claridad de límites | 3/5 | `core` vs. CLI/GUI es real, pero el pacing, la lista de fallos y parte del flujo viven en los frontends. |
| Cohesión | 3/5 | Las funciones del núcleo son concretas; la GUI concentra demasiadas responsabilidades. |
| Acoplamiento | 4/5 | Dependencias mayormente unidireccionales y sin ciclos; penaliza que `gui` importe `cli` y que las políticas estén duplicadas. |
| Duplicidad | 2/5 | El flujo de descarga y el escritor de fallos están duplicados; ya hay divergencia de comportamiento. |
| Testabilidad y robustez | 4/5 | Suite amplia, validación estructural, escritura atómica y redacción de secretos; la GUI no tiene cobertura medida y quedan edge cases. |
| Evolutividad | 3/5 | El núcleo se cambia con bajo riesgo; agregar o modificar una política de descarga obliga a tocar CLI, GUI y tests. |
| **Global** | **3,3/5** | Sólido para su tamaño, con deuda localizada. Apto para crecer con refactors acotados, no con una reescritura. |

## 3. Datos faltantes y supuestos

- **Spec:** no hay documento de arquitectura ni especificación formal; el `README.md` (343 líneas) es la única fuente de promesas. [SPEC] `README.md:8-11`, `README.md:183-205`.
- **Equipo y escala:** no hay información de equipo ni de volumen de tarjetas/usuarios. Se asume uso personal y un maintainer, coherente con el README y el historial. [INFERENCIA]
- **Métricas:** no se ejecutaron tests ni builds; por tanto no se reporta cobertura real, tiempos ni rendimiento. Los 249 tests y 2.953 líneas son un conteo estático de `tests/*.py`. [CÓDIGO]/[FALTA INFO]
- **Plataformas:** se revisó el código y el empaquetado Linux/Windows; no se verificó Windows, macOS ni una instalación limpia del `.deb`. [FALTA INFO]
- **API del núcleo:** no hay compromiso documentado de estabilidad para `eqsl_core` ni para los aliases legacy. [FALTA INFO]
- **Artefacto local:** `Releases/eqsl-card-downloader-1.7.0-x86_64.AppImage` existe en el árbol local y responde 1.7.0, mientras `VERSION` es 1.8.5; está ignorado por git, así que puede ser un residuo. [CÓDIGO]/[FALTA INFO]
- **Muestreo:** se leyeron completos `core`, CLI, GUI, README, empaquetado, CI y las suites clave; no se leyeron línea por línea las 18 suites de tests. No se conectó a eQSL. [CÓDIGO]

## 4. Mapa de módulos y flujo principal

```text
eqsl_core.py (838 líneas)
  ├─ Modelo QSO, nombre canónico y deduplicación
  ├─ Parseo ADIF
  ├─ Validación estructural JPEG/PNG
  ├─ Clasificación y escaneo local multiproceso
  ├─ HTTP eQSL: DownloadInBox, GeteQSL, sesión y reintentos
  └─ Normalización de extensiones y helpers de archivos

eqsl_download.py (608)          eqsl_gui.py (847)
  CLI: argparse, credenciales,    Tk: UI, preferencias,
  progreso, orquestación           workers, orquestación
          │                              │
          └──────────┬───────────────────┘
                     ▼
             eqsl_core.py
```

`gui` importa `cli` para reutilizar el modo consola cuando el binario recibe argumentos: `gui:46`, `gui:833-837`. Es una dependencia de frontend a frontend, deliberada para el binario dual, pero difumina el límite. [CÓDIGO]

**Flujo de descarga:**

```text
credenciales + rango
  → fetch_inbox_adif()        [core:636-697]
  → parse_adif()              [core:420-451]
  → build_by_name()           [core:454-469]
  → scan_local_qsos()         [core:797-838]
  → bucle download_card()     [core:710-794]
       → GeteQSL → URL de imagen → validar → escritura atómica
  → reintento único de fallidos [cli:572-596 / gui:739-750]
  → eqsl_failed_*.txt          [cli:416-428 / gui:118-128]
  → resumen / exit code
```

**Ownership de datos:**

| Entidad | Dueño principal | También la lee/escribe |
|---|---|---|
| QSO, nombre canónico, deduplicación | `core` | CLI y GUI solo consumen |
| Archivos de tarjetas | `core` al escribir | CLI/GUI escanean; nadie limpia variantes antiguas |
| Configuración GUI | `gui` | Solo GUI |
| Lista de fallos | CLI y GUI, duplicada | Ambos escriben el mismo formato con lógica distinta |
| Ritmo de GeteQSL | CLI y GUI, duplicado | `core` solo define la constante |
| Sesión HTTP | `core` | Los frontends la crean y la pasan |

## 5. Matriz funcionalidad ↔ implementación

| Funcionalidad prometida | Dónde vive | Estado | Evidencia |
|---|---|---|---|
| Descargar ADIF de Inbox y Archive | `core` | Cubierta | `README.md:146-149`; `core:636-697` |
| Parseo ADIF mínimo y submodos JT65/JT9 | `core` | Cubierta, con limitación declarada | `README.md:150-152`, `README.md:321`; `core:169-177`, `core:420-451` |
| Nombres canónicos y detección de colisiones | `core` | Cubierta | `README.md:165-181`, `README.md:132-135`; `core:179-190`, `core:454-469` |
| Escaneo local ok/corrupt/missing | `core` | Cubierta | `README.md:153-158`; `core:402-417`, `core:797-838` |
| Validación estructural JPEG/PNG | `core` | Cubierta | `README.md:154-156`; `core:197-350` |
| GeteQSL, scrape de URL CF, extensión real y escritura atómica | `core` | Cubierta | `README.md:159-163`, `README.md:174-177`; `core:700-707`, `core:710-794` |
| Rate limit de 11 s y espera por throttle | Constante en `core`; bucles en CLI/GUI | **Parcial: regla repartida** | `README.md:160-161`; `core:35-36`; `cli:568-569`, `cli:590-591`; `gui:648-649`; `core:746-749` |
| Reintento único y archivo de fallos | `core` para el intento interno; frontends para el pase externo | **Parcial: duplicada** | `README.md:132-135`; `cli:572-596`; `gui:739-753`; `core:718` |
| Validate-only y aviso de extensión | CLI/GUI + `core` | Cubierta | `README.md:80-82`, `README.md:101`, `README.md:157-158`; `cli:323-367`; `gui:564-600` |
| Normalizar extensiones | `core` + CLI/GUI | Cubierta, con bug de métricas | `README.md:105`, `README.md:179-181`; `core:504-560`; `cli:370-388`; `gui:604-616` |
| `--force`, `--only-missing`, `--dry-run` | Solo CLI | Cubierta en CLI; **ausente en GUI** (no prometida) | `README.md:102-104`; `cli:216-232`, `cli:501-536`; acciones GUI `gui:311-326` |
| Credenciales no interactivas | CLI | Cubierta | `README.md:108-110`, `README.md:122-127`; `cli:161-186` |
| Preferencias GUI sin contraseña | GUI | Cubierta | `README.md:45-49`; `gui:85-115`, `gui:364-405` |
| Progreso, log, resumen y abrir carpeta | CLI/GUI | Cubierta | `README.md:41-50`; `cli:53-147`; `gui:131-163`, `gui:328-360`, `gui:789-819` |
| Versión desde `VERSION` | `core` | Cubierta | `README.md:189`, `README.md:289-291`; `core:144-150` |
| AppImage, `.deb` y Windows | `packaging` y CI | Cubierta con verificación parcial | `README.md:252-277`; `.github/workflows/ci.yml:68-99` |
| Códigos de salida | CLI | **Parcial/ambiguo**: normalize devuelve 1 por conflictos/errores y no está en el README | `README.md:129-130`; `cli:367`, `cli:388`, `cli:601` |
| GUI-only en Windows vs. dispatch CLI | GUI/spec | **Ambiguo** | `README.md:59-60`; `gui:833-837`; `packaging/windows/eqsl_win.spec:95` |
| Aliases y `QSO.filename` legacy | `core` | **Implementada sin documentar / deuda menor** | `core:78-79`, `core:188-190`, `core:353-354`, `core:500-501` |

## 6. Hallazgos

| ID | Área | Sev. | Hallazgo | Evidencia | Impacto | Recomendación | Esf. |
|---|---|---|---|---|---|---|---|
| F-01 | Orquestación | **Alto** | El flujo completo de descarga está implementado dos veces: `cli.main()` y `gui._download_worker()/_download_pass()`. Incluye fetch, parseo, escaneo, bucle, espera, reintento, archivo de fallos y resumen. | `[CÓDIGO] cli:460-601`; `[CÓDIGO] gui:618-778`; `[CÓDIGO] cli:416-428` vs. `gui:118-128` | Dos fuentes de verdad. Ya hay divergencia: la GUI no expone `--force`, `--only-missing`, `--dry-run`, `--retries` ni `--delay`; el fallo al escribir la lista es silencioso en GUI. Cada cambio de política se hace dos veces. | Extraer un `run_download`/`DownloadRunner` al núcleo, con callbacks de log/progreso/cancelación y un objeto de opciones. CLI y GUI quedan como adaptadores. Empezar por el escritor de fallos y el bucle/retry. | M |
| F-02 | Reglas de dominio | **Medio** | El ritmo de 11 s vive en los bucles de los frontends, no en `core`. `download_card()` puede llamarse en ráfaga; además, `raise_for_status()` propaga una excepción con la URL y las credenciales, y la redacción depende de que el llamador la envuelva. | `[CÓDIGO] core:35`; `cli:568-569`, `cli:590-591`; `gui:648-649`; `core:742-743`; `cli:391-413`; `gui:638-639` | La regla más importante de la integración externa no tiene un único dueño. Un nuevo frontend o un script que use el núcleo directamente puede saltarse el límite o exponer secretos. | Encapsular pacing y saneamiento en un runner o sesión de tarjetas; documentar `download_card()` como API de bajo nivel. | M |
| F-03 | GUI / cohesión | **Medio** | `EQSLCardGUI` (847 líneas) mezcla construcción de UI, preferencias, validación de fechas, ciclo de workers, orquestación de descarga, escritura de fallos y formato de resumen. Es la clásica clase que hace demasiado. | `[CÓDIGO] gui:188-830`; en especial `gui:618-778`, `gui:364-405`, `gui:821-830` | Difícil de testear sin Tk/display y de cambiar sin tocar la UI. El flujo de descarga de la GUI queda cubierto solo por smoke tests, no por cobertura medida. | Separar preferencias (JSON) y un controlador/presenter de descarga; dejar la clase como vista. Hacerlo de forma gradual, sin reescribir la GUI. | M |
| F-04 | Datos / archivos | **Medio** | Si una tarjeta se re-descarga con otra extensión real (por ejemplo, un `.jpg` legacy corrupto que ahora llega como PNG), se escribe `.png` pero no se elimina el `.jpg` viejo. Quedan dos archivos para el mismo QSO y la validación puede seguir reportando el corrupto. | `[CÓDIGO] core:388-417`; `[CÓDIGO] core:782-788`; `[SPEC] README.md:176-181` | Duplicados en disco y falsos positivos de corrupción. El usuario cree que la re-descarga limpió el problema, pero `--validate-only` sigue viendo el archivo viejo. | Tras la escritura atómica exitosa, detectar y eliminar o mover las otras extensiones del mismo `base_name`, solo si siguen el patrón de tarjeta, dejando log. Añadir test del caso legacy. | S |
| F-05 | GUI / validación | **Medio** | El año de la GUI solo se valida como “4 dígitos”; `"0000"` pasa y `date(0, 1, 1)` lanza `ValueError` no capturado. | `[CÓDIGO] gui:468-475` | Excepción en el callback, sin diálogo claro; la acción no arranca y el usuario no sabe por qué. | Validar un rango razonable (por ejemplo 1–9999 o 1900–2100) y capturar `ValueError`; test con `"0000"`. | S |
| F-06 | GUI / cancelación | **Bajo** | Cancelar durante el escaneo o la descarga no produce un estado “cancelado”: `_download_pass()` corta el bucle, pero `_download_worker()` sigue y emite “Download finished” con un resumen que no informa cuántas tarjetas quedaron pendientes. | `[CÓDIGO] gui:625-626`; `[CÓDIGO] gui:737-768` | El usuario puede creer que terminó todo; el resumen no cuadra con la realidad. Además, cerrar con una tarea activa destruye la ventana sin esperar al worker. | Trackear `cancelled` y `pending`; emitir un resumen de cancelación (“X de Y”) y no presentarlo como descarga completa. Probar cancelación antes del primer card y a mitad del pase. | S |
| F-07 | Normalización / métricas | **Bajo** | Las estadísticas de `normalize_extensions()` no cuadran: un archivo con firma conocida pero contenido inválido incrementa `checked` y sale por `continue` sin sumar a ninguna categoría; un error de lectura también deja solo `checked`. | `[CÓDIGO] core:526-541`; stats `core:514-521` | Resumen engañoso; no se sabe cuántos archivos se omitieron por corruptos o ilegibles. | Añadir contador `invalid`/`skipped` o clasificar en `errors`; garantizar que `checked` sea la suma de categorías. Test con JPEG truncado y error de lectura. | S |
| F-08 | CLI / contrato | **Bajo** | No se validan combinaciones de flags: `--validate-only` + `--normalize-extensions` ejecuta solo validación; un rango de fechas con `--normalize-extensions` se acepta y se ignora. Además, el exit code 1 por conflictos/errores de normalize no está documentado. | `[CÓDIGO] cli:206-232`; `[CÓDIGO] cli:442-445`; `[CÓDIGO] cli:370-388`; `[SPEC] README.md:129-130` | El usuario puede creer que normalizó o filtró y no ocurrió; el contrato del CLI es ambiguo. | Hacer los flags mutuamente excluyentes o documentar la precedencia; rechazar fechas con normalize o aplicarlas; actualizar el README con el código de salida de normalize. | S |
| F-09 | Duplicidad / errores | **Bajo** | `_write_failures` está duplicado. La versión GUI no loguea el fallo de escritura, así que el usuario no se entera si la lista de fallos no se guardó. | `[CÓDIGO] cli:416-428`; `[CÓDIGO] gui:118-128`; uso GUI `gui:751-753` | Pérdida silenciosa del mecanismo de recuperación y divergencia entre frontends. | Mover la función al núcleo, devolver `(path, error)` y hacer que ambos frontends logueen igual. | S |

**Deuda menor no incluida en la tabla:** los aliases `is_valid_jpeg`, `list_local_jpgs`, `LOCAL_JPG_DATE_RE` y `QSO.filename()` siguen existiendo; en producción solo se usan desde tests. `QSO.filename()` devuelve `.jpg` fijo, aunque la app ya usa la extensión real. Es compatibilidad deliberada, pero no está documentada y puede confundir a un consumidor externo. [CÓDIGO] `core:78-79`, `core:188-190`, `core:353-354`, `core:500-501`.

## 7. Solapamientos y duplicidades

- **Duplicación accidental, corregir:** el flujo de descarga CLI/GUI (`cli:460-601` vs. `gui:618-778`), el escritor de fallos (`cli:416-428` vs. `gui:118-128`) y el wrapper de errores de descarga (`cli:391-413` vs. `gui:628-639`). [CÓDIGO]
- **Duplicación accidental, corregir:** el flujo de validación se repite en `cli:323-367` y `gui:564-600`; el resumen se construye inline en el CLI y con `format_summary` en la GUI (`gui:131-163`). [CÓDIGO]
- **Duplicación deliberada, mantener:** los textos, barras de progreso, diálogos y formularios de credenciales deben ser distintos en CLI y GUI. No es deuda. [INFERENCIA]
- **Solapamiento no dañino:** `detect_image_kind()`, `_is_valid_image_bytes()`, `extension_mismatch()` y `normalize_extensions()` comparten la detección de formato, pero tienen propósitos distintos (diagnóstico, validación, aviso y renombrado). No se trataría como duplicación a eliminar. [CÓDIGO]
- **Código muerto/legado:** aliases y `QSO.filename()`; si no hay consumidores externos, conviene deprecarlos y retirarlos en una versión menor. [CÓDIGO]

## 8. Riesgos

| Riesgo | Prob. | Impacto | Evidencia / nota |
|---|---|---|---|
| Cambio del HTML o de las frases de eQSL | Media | Alto | El scraping depende de frases y patrones: `README.md:322-323`; `core:56-67`, `core:700-707`. Mitigado por fixtures, pero no hay contrato formal. |
| Saltarse el rate limit desde un nuevo caller | Baja | Alto | F-02. El flujo actual lo respeta; el riesgo aparece al reutilizar `core` fuera de CLI/GUI. |
| Divergencia GUI/CLI al cambiar el flujo | Media | Medio | F-01. La GUI ya no tiene paridad de opciones y el archivo de fallos se comporta distinto. |
| Duplicados por cambio de extensión | Media | Bajo | F-04. Más probable con archivos legacy `.jpg` que contienen PNG. |
| Dependencias GUI incompletas en el `.deb` | Media | Medio | `[FALTA INFO]` `packaging/linux/build_deb.sh:126` declara solo `libc6` y `libxcb1`; el CI solo prueba `--version` del payload (`.github/workflows/ci.yml:82-99`), no arranca la GUI en un sistema limpio. Verificar con `ldd` y contenedor limpio. |
| Credenciales en la query string | Alta (inherente) | Alto | `README.md:317-320`; `core:647-653`. La API de eQSL lo impone; se mitiga con HTTPS y redacción, pero el riesgo residual existe. |
| Colisiones de nombre con pérdida de una tarjeta | Baja | Medio | `README.md:133-135`; `core:454-469`. Documentado; el “último gana” puede descartar una QSO. |
| Cierre con tarea activa | Baja | Bajo | `gui:821-830`; el worker es daemon y puede dejar un `.part` o terminar sin resumen. |

## 9. Plan

### Ahora (días)

1. **Un solo dueño de la lista de fallos:** mover `_write_failures` a `eqsl_core` y hacer que devuelva el error; ambos frontends loguean lo mismo. Resultado: comportamiento idéntico y testeable. (F-09)
2. **Cerrar grietas de entrada:** validar el año de la GUI, hacer mutuamente excluyentes `--validate-only` y `--normalize-extensions`, y documentar el exit code de normalize. Resultado: menos estados ambiguos. (F-05, F-08)
3. **Resumen de cancelación honesto:** trackear pendientes y emitir “Cancelado: X de Y” en lugar de “Download finished”. Resultado: el usuario sabe qué falta. (F-06)
4. **Métricas de normalize coherentes:** añadir categoría de inválidos/ilegibles y garantizar que los totales cuadren. Resultado: diagnóstico fiable. (F-07)
5. **Test de regresión para el caso legacy:** `.jpg` corrupto + PNG nuevo no debe dejar un falso corrupto. (F-04)

### Siguiente (semanas)

6. **Runner de descarga único en el núcleo:** extraer fetch → parse → scan → download → retry → failures → resumen, con un objeto de opciones (`force`, `only_missing`, `dry_run`, `retries`, `delay`) y callbacks de log/progreso/cancelación. CLI y GUI pasan a ser adaptadores finos. Resultado: una sola política de pacing, reintento y fallos; paridad funcional comprobable. (F-01, F-02)
7. **GUI más delgada:** separar preferencias y controlador/presenter; mantener Tkinter. Resultado: tests de flujo sin depender de una ventana. (F-03)
8. **Empaquetado verificable:** ejecutar la GUI del `.deb` en un contenedor limpio y revisar `ldd` del bundle; añadir smoke test de arranque, no solo `--version`. Resultado: menos riesgo de instalación rota.

### Qué NO cambiar

- **No reescribir el núcleo ni dividirlo en paquetes por estética:** 838 líneas con secciones claras es proporcionado. [INFERENCIA]
- **No tocar los validadores JPEG/PNG, el parser ADIF ni la escritura atómica** sin una razón muy concreta: están bien aislados y cubiertos por tests. [CÓDIGO]
- **No añadir DDD, capas hexagonales, CQRS, microservicios ni plugins:** no hay tamaño ni equipo que lo justifiquen.
- **No cambiar Tkinter por Qt/Electron:** la GUI es pequeña y Tkinter mantiene el despliegue simple. [INFERENCIA]
- **No paralelizar descargas:** el límite de eQSL es la restricción principal; la secuencialidad es deliberada y correcta. [SPEC] `README.md:324-325`.
- **No eliminar la persistencia en archivos ni introducir una base de datos:** el estado basado en archivos es una fortaleza para esta app.
- **No bajar los umbrales de cobertura ni retirar los tests de propiedades, fault injection o mutación.**

## 10. Preguntas abiertas

1. ¿Se busca paridad funcional entre GUI y CLI (`force`, `only-missing`, `dry-run`, `retries`, `delay`) o la GUI debe ser deliberadamente más simple?
2. ¿La aplicación es solo personal o se distribuye a terceros? Eso cambia la prioridad del soporte, del empaquetado y de la compatibilidad de API.
3. ¿Se quiere soportar macOS? Hoy el código tiene algún camino macOS, pero el empaquetado y la configuración no están preparados. [FALTA INFO]
4. ¿Hay consumidores externos de `eqsl_core`? Si no los hay, ¿se pueden retirar los aliases legacy y `QSO.filename()`?
5. ¿El ejecutable de Windows debe aceptar argumentos de CLI? Si la respuesta es no, conviene desactivar explícitamente ese dispatch en el binario sin consola.
6. ¿`--normalize-extensions` debe respetar el rango de fechas o ser siempre de carpeta completa? Hay que decidirlo y documentarlo.
7. ¿Se puede añadir un test de integración con un servidor HTTP local que simule el pipeline completo, sin depender de eQSL?
8. ¿El AppImage 1.7.0 de `Releases/` es un residuo local que se puede borrar o se publica intencionalmente junto a la versión 1.8.5?

## 11. Seguimiento de implementación (2026-12-10)

Implementado sobre el árbol posterior a `40ee2f4`:

- **F-01 / F-09:** flujo único `run_download()` en `eqsl_core`, con `DownloadOptions` y
  `DownloadResult`; CLI y GUI son adaptadores. El escritor de fallos vive en el núcleo y
  devuelve `(path, error)`.
- **F-02:** el runner es dueño del pacing, reintento externo, cancelación y lista de fallos;
  `_raise_for_status()` redacta credenciales en errores HTTP del núcleo.
- **F-04:** las variantes anteriores de la misma tarjeta se archivan como `<nombre>.bak`.
- **F-05:** la GUI valida el año entre 1900 y 2100.
- **F-06:** cancelación honesta: resumen “cancelado” con pendientes, sin lista de fallos, barra
  que no llega al 100%, y cancelación también durante escaneo/validación.
- **F-07:** `normalize_extensions()` valida el contenido antes de contar `ok` y agrega
  `invalid`, `unreadable` y `would_rename`.
- **F-08:** se rechazan combinaciones ignoradas (`--validate-only` + `--normalize-extensions`,
  `--force`/`--only-missing` con modos locales, fechas con normalize).

Verificación local: **301 tests no-GUI + 27 GUI**, todos pasan; cobertura **95%** en
`eqsl_core` + `eqsl_download`. No se hizo el refactor F-03 de presenter/controller: tras
extraer el runner, la GUI ya no concentra la orquestación.

El smoke test del `.deb` publicado en un Debian 12 mínimo encontró un problema real: con
`--no-install-recommends`, la GUI abortaba con `failed to allocate font` porque faltaba
`/etc/fonts/fonts.conf`. Se agregó `fontconfig-config` a `Depends` y se publicó **1.9.1**.
El instalador de Windows también se verificó y el smoke test quedó automatizado en el
workflow de release: instala en silencio, comprueba la versión, lanza la GUI y verifica que
la ventana siga viva. `.github/workflows/windows-smoke.yml` permite repetir la prueba sobre
un artefacto ya publicado.

**1.10.0** agrega además las opciones **Force re-download** y **Only missing** en la GUI,
mutuamente excluyentes y equivalentes a los flags del CLI.
