# Checklist de QA manual y release

Este documento cubre lo que la automatización no puede comprobar (especialmente
eQSL real, que no se contacta desde CI).

## Antes de etiquetar una release

1. `VERSION` coincide con el tag `vX.Y.Z` que se va a publicar.
2. CI completo en verde en Linux y Windows (tests, cobertura, GUI, smokes de
   AppImage, `.deb` e instalador Windows).
3. `mutmut` semanal/manual sin regresiones evidentes en `eqsl_core`; los
   supervivientes nuevos se triagean o se justifican.
4. Revisar que `README.md` y `docs/qa-checklist.md` sigan describiendo el
   comportamiento real.

## Smoke manual con eQSL (sin credenciales en CI)

Usar una cuenta propia y un rango pequeño; nunca commitear tarjetas, logs con
consultas ni credenciales.

1. Ejecutar `--dry-run` con un rango con QSOs conocidos y comprobar que lista
   pendientes sin descargar ni crear archivos inesperados.
2. Ejecutar una descarga real pequeña desde el AppImage, el `.deb` instalado y
   el instalador Windows.
3. Verificar que las tarjetas tienen extensión `.jpg`/`.png` correcta, abren
   como imágenes válidas y que una segunda ejecución las considera válidas.
4. Probar `--validate-only`, `--normalize-extensions --dry-run` y un Stop en la
   GUI a mitad de descarga.
5. Comprobar el resumen final y que `eqsl_failed_YYYYMMDD.txt` solo aparece si
   hubo fallos no recuperados.

## Actualización de fixtures HTML de eQSL

Los fixtures de `tests/fixtures/` son sintéticos y versionados. Si eQSL cambia
su HTML:

1. Capturar manualmente la página o un fragmento representativo.
2. Eliminar credenciales, cookies, tokens, datos personales y URLs con query
   sensible.
3. Guardar el fragmento sanitizado en `tests/fixtures/` y añadir/ajustar un
   test de comportamiento en `tests/test_golden.py` que ejecute el código real
   (no solo que compruebe texto del fixture).
4. Incluir variaciones de mayúsculas, comillas, espacios, entidades HTML y
   errores de login/no-QSO cuando sea relevante.

## Verificación de artefactos publicados

1. `sha256sum -c SHA256SUMS`.
2. `gh attestation verify <artefacto> --repo fsclavo/eqsl-download`.
3. Revisar el SBOM CycloneDX adjunto (`sbom-linux.cdx.json` /
   `sbom-windows.cdx.json`).
4. Repetir el smoke de Windows con `.github/workflows/windows-smoke.yml` si se
   quiere validar el instalador ya publicado en otro entorno.
