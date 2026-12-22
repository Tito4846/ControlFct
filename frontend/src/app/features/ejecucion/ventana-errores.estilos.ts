/** Estilos de la ventana de hallazgos (va dentro del HTML de SweetAlert). */
export const ESTILOS = `
  <style>
    /* El popup es una grilla: título, contenido y pie. El contenido toma el alto que
       queda (minmax(0, 1fr)) y scrollea; «Cerrar» nunca se va de la pantalla. */
    .ve-popup { max-height: calc(94vh / var(--zoom)); grid-template-rows: auto minmax(0, 1fr) auto; padding: 0; border-radius: 16px; overflow: hidden; }
    .ve-popup .swal2-title { padding: 20px 72px 14px 32px; font-size: 1.4em; font-weight: 800; text-align: left; color: var(--color-texto); border-bottom: 1px solid var(--color-borde); }
    .ve-popup .swal2-close { position: absolute; top: 14px; right: 14px; width: 44px; height: 44px; margin: 0; border-radius: 10px; font-size: 2rem; color: var(--color-tenue); }
    .ve-popup .swal2-close:hover { background: var(--color-panel-alt); color: var(--color-texto); }
    .ve-popup .swal2-close:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; box-shadow: none; }
    .ve-popup .swal2-html-container { margin: 0; padding: 18px 32px 22px; min-height: 0; max-height: none; overflow-y: auto; overflow-x: hidden; overscroll-behavior: contain; background: var(--color-panel-alt); }
    .ve-popup .swal2-actions { margin: 0; padding: 12px 32px; width: 100%; justify-content: flex-end; border-top: 1px solid var(--color-borde); background: var(--color-panel); box-sizing: border-box; }
    .ve-popup .swal2-confirm { min-height: 44px; min-width: 140px; margin: 0; padding: 10px 28px; border-radius: 10px; font-size: 1rem; font-weight: 700; }
    .ve { text-align: left; color: var(--color-texto); font-size: 14px; }

    /* Debajo del título: cliente y período. */
    .ve-cabeza { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin: 0 0 14px; }
    .ve-cabeza .ve-sub { margin: 0; }
    .ve-descargar:disabled { opacity: .6; cursor: progress; }
    .ve-sub { margin: 0 0 14px; color: var(--color-tenue); font-size: 14.5px; font-weight: 600; }

    /* Solo si hay errores graves: el resultado no es confiable. */
    .ve-grave-aviso { display: flex; align-items: center; gap: 12px; margin: 0 0 14px; padding: 12px 16px; border: 1px solid var(--color-error-borde); border-radius: 12px; background: var(--color-error-suave); color: var(--color-error-texto); font-size: 14.5px; line-height: 1.4; }
    .ve-grave-icono { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: 999px; background: var(--color-panel); border: 1.5px solid var(--color-error-borde); color: var(--color-error); font-weight: 900; }

    /* Resumen: una fila por cliente, con Ventas y Compras al lado. */
    .ve-kpis { margin: 0 0 14px; padding: 0; border: 1px solid var(--color-borde); border-radius: 12px; background: var(--color-panel); overflow: hidden; list-style: none; }
    .ve-kpi { display: flex; align-items: stretch; }
    .ve-kpi + .ve-kpi { border-top: 1px solid var(--color-borde); }
    .ve-kpi-cab { flex: 0 0 260px; display: flex; flex-direction: column; justify-content: center; gap: 2px; min-width: 0; padding: 10px 16px; box-sizing: border-box; }
    .ve-kpi-cab[hidden] { display: none; }
    .ve-kpi-nombre { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 15px; font-weight: 700; color: var(--color-texto); }
    .ve-kpi-estado { font-size: 13px; font-weight: 700; }
    .ve-kpi-ok .ve-kpi-estado { color: var(--color-ok-texto); }
    .ve-kpi-mal .ve-kpi-estado { color: var(--color-aviso-texto); }
    .ve-kpi-mods { flex: 1; display: flex; min-width: 0; }
    .ve-kpi-mods > .ve-kpi-num { align-self: center; padding: 10px 16px; }
    .ve-kpi-mod { flex: 1; min-width: 0; padding: 10px 16px; border-left: 1px solid var(--color-borde); }
    .ve-kpi-cab[hidden] + .ve-kpi-mods > .ve-kpi-mod:first-child { border-left: 0; }
    .ve-kpi-mod-cab { display: flex; align-items: baseline; gap: 10px; margin-bottom: 2px; }
    .ve-kpi-op { font-size: 14.5px; font-weight: 700; color: var(--color-texto); }
    .ve-kpi-mod-estado { font-size: 13px; font-weight: 700; color: var(--color-ok-texto); white-space: nowrap; }
    .ve-kpi-mod-mal .ve-kpi-mod-estado { color: var(--color-aviso-texto); }
    .ve-kpi-num, .ve-kpi-cant { display: block; font-size: 13px; line-height: 1.45; color: var(--color-suave); font-variant-numeric: tabular-nums; }
    .ve-kpi-num b { font-weight: 700; color: var(--color-texto); }
    .ve-kpi-cant { color: var(--color-tenue); }
    .ve-kpi-cant b { font-weight: 600; color: var(--color-suave); }
    /* La fila como filtro: clic para ver ese cliente. Elegido uno, los demás se guardan
       hasta tocar «Ver otro cliente». */
    .ve-kpi[data-tarjeta] { cursor: pointer; }
    .ve-kpi[data-tarjeta]:hover { background: var(--color-acento-fondo); }
    .ve-kpi[data-tarjeta]:focus-visible { outline: 2px solid #2563eb; outline-offset: -2px; }
    .ve-kpis[data-filtrando] .ve-kpi { border-top: 0; }
    .ve-kpis[data-filtrando] .ve-kpi[aria-pressed='false'] { display: none; }
    .ve-error[hidden] { display: none; }
    .ve-filtro-tarjeta { display: inline-flex; align-items: center; gap: 8px; margin-left: auto; font-size: 13.5px; font-weight: 600; color: var(--color-acento-texto); }
    .ve-filtro-tarjeta[hidden] { display: none; }
    .ve-barra[hidden], .ve-guia[hidden] { display: none; }
    /* Sin cliente elegido: en lugar de la lista, cómo seguir. */
    .ve-guia { margin: 4px 0 0; padding: 28px 16px; border: 1px dashed var(--color-borde); border-radius: 12px; background: var(--color-panel); color: var(--color-tenue); font-size: 15px; font-weight: 600; text-align: center; }
    .ve-limpiar { min-height: 34px; border: 1px solid var(--color-info-borde); background: var(--color-panel); color: var(--color-acento-texto); font: inherit; font-size: 13.5px; font-weight: 700; padding: 4px 14px; border-radius: 999px; cursor: pointer; }
    .ve-limpiar:hover { background: var(--color-acento-fondo); border-color: #2563eb; }
    .ve-limpiar:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }

    /* Filtros (Todos | Error | Subir a Xubio | A revisar): pestañas grandes, una por tipo. */
    /* top negativo = el relleno de arriba del contenedor: sin eso la barra se pega 16 px
       más abajo del borde y por ese hueco se ve pasar la lista. */
    .ve-barra { position: sticky; top: -16px; z-index: 3; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin: 0 -28px 14px; padding: 10px 28px; background: color-mix(in srgb, var(--color-panel-alt) 96%, transparent); border-bottom: 1px solid var(--color-borde); backdrop-filter: blur(4px); }
    .ve-empresa { margin: 0; font-size: 13px; font-weight: 800; text-transform: uppercase; letter-spacing: .05em; color: var(--color-suave); }
    .ve-filtros { display: flex; flex-wrap: wrap; gap: 8px; }
    .ve-pills { display: inline-flex; flex-wrap: wrap; gap: 2px; padding: 3px; border-radius: 9px; background: var(--color-panel-alt); }
    .ve-chip { display: inline-flex; align-items: center; gap: 8px; min-height: 40px; border: 1px solid var(--color-borde); background: var(--color-panel); color: var(--color-suave); font: inherit; font-size: 14px; font-weight: 700; padding: 6px 14px; border-radius: 10px; cursor: pointer; white-space: nowrap; transition: background-color .15s, border-color .15s; }
    .ve-pill { min-height: 32px; padding: 4px 12px; border: 0; border-radius: 7px; background: none; color: var(--color-tenue); font: inherit; font-size: 13px; font-weight: 700; cursor: pointer; white-space: nowrap; }
    .ve-pill:hover { color: var(--color-acento-texto); }
    .ve-pill[aria-pressed='true'] { background: var(--color-panel); color: var(--color-acento-texto); box-shadow: 0 1px 4px rgba(15, 23, 42, 0.12); }
    .ve-chip:hover:not(:disabled) { border-color: #2563eb; background: var(--color-acento-fondo); }
    .ve-chip:focus-visible, .ve-pill:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }
    .ve-chip[aria-pressed='true'] { background: #1d4ed8; border-color: #1d4ed8; color: #fff; }
    .ve-chip:disabled { opacity: .45; cursor: not-allowed; }
    .ve-chip[hidden] { display: none; }
    /* «Error» solo aparece si hay: en rojo, para resolverlo primero. */
    .ve-chip-error { border-color: var(--color-error-borde); background: var(--color-error-suave); color: var(--color-error-texto); }
    .ve-chip-error:hover:not(:disabled) { border-color: var(--color-error); background: var(--color-error-suave); }
    .ve-chip-error .ve-chip-num { background: var(--color-error-suave); color: var(--color-error-texto); }
    .ve-chip-error[aria-pressed='true'] { background: var(--color-error); border-color: var(--color-error); color: #fff; }
    .ve-chip-num { display: inline-flex; align-items: center; justify-content: center; min-width: 22px; height: 22px; padding: 0 6px; border-radius: 999px; background: var(--color-panel-alt); color: var(--color-suave); font-size: 12.5px; font-weight: 800; }
    .ve-chip[aria-pressed='true'] .ve-chip-num { background: rgba(255, 255, 255, 0.22); color: #fff; }

    .ve-grupo + .ve-grupo { margin-top: 24px; }
    .ve-grupo[hidden], .ve-bloque[hidden] { display: none; }
    .ve-cliente { margin: 0 0 10px; font-size: 14px; font-weight: 800; text-transform: uppercase; letter-spacing: .05em; color: var(--color-suave); }

    /* Bloques, todos iguales: qué es y cuántos; qué hacer; la barra de acciones; la tabla.
       «clip» (y no «hidden») deja que la barra quede pegada arriba al bajar. */
    .ve-error { background: var(--color-panel); border: 1px solid var(--color-borde); border-radius: 12px; margin-bottom: 14px; overflow: clip; }
    .ve-error summary { cursor: pointer; display: flex; align-items: flex-start; gap: 12px; padding: 14px 18px 12px; list-style: none; }
    .ve-error summary:focus-visible { outline: 2px solid #2563eb; outline-offset: -2px; }
    .ve-error summary::-webkit-details-marker { display: none; }
    .ve-cab { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
    .ve-linea { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
    .ve-insignia { font-size: 12px; font-weight: 800; padding: 3px 9px; border-radius: 6px; white-space: nowrap; }
    .ve-titulo { font-weight: 700; font-size: 15.5px; line-height: 1.35; color: var(--color-texto); }
    .ve-cantidad { font-weight: 600; color: var(--color-tenue); }
    .ve-que-hacer { display: block; max-width: 120ch; color: var(--color-suave); font-size: 13.5px; font-weight: 500; line-height: 1.5; }
    .ve-etiqueta, .ve-meta { font-size: 12.5px; font-weight: 600; color: var(--color-tenue); white-space: nowrap; }
    .ve-etiqueta::before, .ve-meta::before { content: '·'; margin-right: 10px; }
    /* La barra de cada bloque: filtros a la izquierda, acciones a la derecha. */
    .ve-acc { position: sticky; top: 42px; z-index: 2; display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; margin: 0 -18px 12px; padding: 8px 18px; border-block: 1px solid var(--color-borde); background: var(--color-panel); }
    .ve-acciones { display: flex; flex: 1; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
    .ve-mail-op[hidden] { display: none; }
    /* «Subir a Xubio»: una fila por operación, subir primero y los mails después. */
    .ve-op-acciones { display: flex; flex: 1 1 100%; flex-wrap: wrap; align-items: center; gap: 8px; }
    .ve-op-acciones > [data-op-mail] { display: flex; flex-wrap: wrap; gap: 8px; margin-left: auto; }
    .ve-op-nombre { min-width: 68px; font-size: 14px; font-weight: 700; color: var(--color-texto); }
    /* Los botones de Gmail: iguales en todos lados, azules para distinguirlos del verde de Xubio. */
    .ve-boton.ve-boton-gmail { background: var(--color-panel); border: 1px solid var(--color-borde-input); color: var(--color-acento-texto) !important; }
    .ve-boton.ve-boton-gmail:hover:not(:disabled) { background: var(--color-acento-fondo); border-color: #2563eb; }
    .ve-boton.ve-boton-gmail:disabled { background: var(--color-panel-alt); color: var(--color-tenue) !important; }
    .ve-boton[hidden] { display: none; }
    .ve-mails { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 14px; margin: 0 0 12px; color: var(--color-tenue); font-size: 13.5px; }
    .ve-mails[hidden] { display: none; }
    .ve-mails strong { color: var(--color-suave); }
    .ve-enlace { padding: 0; border: 0; background: none; color: var(--color-acento-texto); font: inherit; font-weight: 700; text-decoration: underline; text-underline-offset: 3px; cursor: pointer; }
    .ve-enlace:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; border-radius: 3px; }
    .ve-boton.ve-boton-guardado { background: var(--color-ok-suave); border-color: var(--color-ok-borde); color: var(--color-ok-texto) !important; }
    .ve-boton[aria-busy='true'] { opacity: .7; cursor: progress; }
    .ve-mail-con-pista { display: inline-flex; align-items: stretch; }
    .ve-mail-con-pista > .ve-boton-gmail { border-top-right-radius: 0; border-bottom-right-radius: 0; }
    .ve-mail-manual { display: inline-flex; align-items: center; padding: 0 12px; border: 1px solid var(--color-borde-input); border-left: 0; border-radius: 0 9px 9px 0; background: var(--color-panel); font: 600 13px/1 inherit; color: var(--color-tenue); cursor: pointer; white-space: nowrap; }
    .ve-mail-manual:hover { background: var(--color-panel-alt); color: var(--color-acento-texto); }
    .ve-mail-manual:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 2px; border-radius: 3px; }
    .ve-boton { border: 0; cursor: pointer; font-family: inherit; display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 38px; box-sizing: border-box; font-size: 14px; font-weight: 700; padding: 6px 16px; border-radius: 9px; background: #2563eb; color: #fff !important; text-decoration: none; white-space: nowrap; }
    .ve-boton:hover:not(:disabled) { background: #1d4ed8; }
    .ve-boton:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 2px; }
    /* Lo que corrige o carga en Xubio: verde. */
    .ve-boton-chico { background: var(--color-ok); }
    .ve-boton-chico:hover:not(:disabled) { background: var(--color-ok-texto); }
    .ve-boton:disabled { background: var(--color-borde-input); color: #f8fafc !important; cursor: not-allowed; box-shadow: none; }
    .ve-plegar { flex: none; padding: 4px 8px; border-radius: 8px; font-size: 12.5px; font-weight: 600; color: var(--color-tenue); white-space: nowrap; }
    .ve-error summary:hover .ve-plegar { color: var(--color-acento-texto); background: var(--color-panel-alt); }
    .ve-plegar::after { content: attr(data-cerrado); }
    details[open] > summary .ve-plegar::after { content: attr(data-abierto); }
    .ve-cuerpo { padding: 0 18px 18px; }

    /* El color va solo en la insignia: dice de qué tipo es sin teñir todo el bloque. */
    .ve-subir .ve-insignia { background: var(--color-info-suave); color: var(--color-acento-texto); }
    .ve-grave .ve-insignia, .ve-mal .ve-insignia { background: var(--color-error-suave); color: var(--color-error-texto); }
    .ve-aviso .ve-insignia { background: var(--color-aviso-suave); color: var(--color-aviso-texto); }
    .ve-info .ve-insignia { background: var(--color-panel-alt); color: var(--color-suave); }

    .ve-vacio { margin: 0; padding: 12px 14px; border-radius: 10px; background: var(--color-panel); color: var(--color-suave); }
    .ve-resumen-info { margin: 0 0 10px; color: var(--color-suave); font-weight: 600; }

    .ve-aviso-liq { margin: 0 0 12px; padding: 10px 14px; border-radius: 8px; border: 1px solid var(--color-aviso-borde); background: var(--color-aviso-suave); color: var(--color-aviso-texto); font-size: 14px; line-height: 1.5; }
    .ve-detalle { margin: 0 0 12px; max-width: 110ch; color: var(--color-suave); font-size: 14px; line-height: 1.55; }
    .ve-mas { margin: 8px 0 0; font-size: 13px; color: var(--color-tenue); }

    /* Grilla de ancho fijo: entra en la ventana, la razón social se corta con «…». */
    .ve-grilla { border: 1px solid var(--color-borde); border-radius: 10px; overflow: hidden; background: var(--color-panel); }
    .ve-grilla tbody:not(.ve-par) tr:hover td { background: var(--color-panel-alt); }
    .ve-grilla table { border-collapse: collapse; width: 100%; table-layout: fixed; font: 13.5px 'Segoe UI', Arial, sans-serif; }
    .ve-grilla col.c-hecho { width: 42px; }
    .ve-grilla th.h-hecho, .ve-grilla td.hecho { text-align: center; padding-left: 0; padding-right: 0; vertical-align: middle; }
    .ve-grilla td.hecho input { width: 18px; height: 18px; margin: 0; cursor: pointer; accent-color: var(--color-ok); }
    .ve-grilla td.hecho input:disabled { cursor: not-allowed; }
    /* Lo ya cargado / resuelto queda apagado (sigue a la vista). */
    .ve-grilla tbody.ve-hecha td:not(.hecho) { opacity: .45; text-decoration: line-through; text-decoration-color: #94a3b8; }
    /* Destildada: no va a Xubio (sigue a la vista, apagada). */
    .ve-grilla tbody.ve-excluida td:not(.hecho) { opacity: .4; }
    .ve-grilla th.h-hecho input { width: 18px; height: 18px; margin: 0; cursor: pointer; accent-color: #2563eb; vertical-align: middle; }
    .ve-subir .ve-grilla td.hecho input { accent-color: #2563eb; }
    /* «Usar dato ARCA» / «Mantener Xubio», debajo de la corrección. */
    .ve-grilla tbody.ve-elegido td { background: var(--color-ok-suave); }
    .ve-mal .ve-grilla td.hecho input { accent-color: var(--color-ok); }
    .ve-aplicar-estado { font-size: 13.5px; font-weight: 600; color: var(--color-suave); }
    .ve-grilla td.copiable { cursor: copy; }
    .ve-grilla td.copiable:hover { text-decoration: underline dotted; }
    .ve-grilla td.ve-copiado { background: var(--color-ok-suave) !important; }
    .ve-grilla col.c-origen { width: 68px; }
    .ve-grilla col.c-op { width: 68px; }
    .ve-grilla col.c-fecha { width: 94px; }
    .ve-grilla col.c-tipo { width: 70px; }
    .ve-grilla col.c-comp { width: 160px; }
    .ve-grilla col.c-cuit { width: 122px; }
    .ve-grilla col.c-nota { width: 162px; }
    .ve-grilla col.c-total { width: 118px; }
    .ve-grilla td.ve-con-desglose { cursor: help; text-decoration: underline dotted #94a3b8; text-underline-offset: 3px; }
    .ve-grilla td.ve-negativo { color: var(--color-error-texto); }
    .ve-totales-nota { font-weight: 500; color: var(--color-tenue); }
    /* Tooltip del IVA: aparece al instante (sin la demora del «title» del navegador). */
    .ve-tip { position: fixed; z-index: 3000; max-width: 360px; padding: 6px 10px; border-radius: 6px; background: #0f172a; color: #fff; font: 600 12.5px 'Segoe UI', Arial, sans-serif; white-space: nowrap; pointer-events: none; box-shadow: 0 4px 14px rgba(15, 23, 42, .25); }
    .ve-tip[hidden] { display: none; }
    .ve-grilla tfoot td { padding: 9px 10px; border-top: 2px solid var(--color-borde); background: var(--color-panel-alt); font-weight: 700; color: var(--color-texto); white-space: nowrap; }
    .ve-grilla tfoot td.ve-totales-etiqueta { text-align: right; color: var(--color-suave); }
    .ve-grilla col.c-corr { width: 200px; }
    .ve-grilla col.c-corr-ancha { width: 312px; }
    .ve-grilla th { background: var(--color-panel-alt); color: var(--color-suave); font-size: 12.5px; font-weight: 700; text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--color-borde); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .ve-grilla th.num { text-align: right; }
    /* «Columnas no suman»: los títulos de ARCA van enteros (en dos renglones si hace falta). */
    .ve-grilla table.ve-suma th { white-space: normal; vertical-align: bottom; line-height: 1.25; }
    /* Diferencias de IVA: fondo azul, el mismo color que tienen en el Excel. */
    .ve-grilla tbody.ve-par[data-clase='iva'] td { background: var(--color-iva); }
    .ve-grilla tbody.ve-par[data-clase='iva'] td.marca { box-shadow: inset 0 0 0 1.5px #2b7ab8; }
    .ve-grilla tbody.ve-par[data-clase='iva'] .ve-valor-error { background: #2b6cb0; }
    .ve-grilla th.h-corr { color: var(--color-error-texto); border-left: 1px solid var(--color-borde); }
    .ve-grilla td { padding: 8px 10px; border-bottom: 1px solid var(--color-borde); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .ve-grilla tbody:last-child tr:last-child td { border-bottom: 0; }
    /* Cada par ARCA/Xubio es un mini-bloque: línea fina punteada adentro y
       borde marcado (con aire debajo de Xubio) entre un par y el siguiente. */
    .ve-grilla tbody.ve-par td { border-bottom: 0; }
    .ve-grilla tbody.ve-par tr + tr td { border-top: 1px dashed var(--color-borde); }
    .ve-grilla tbody.ve-par tr:last-child td { padding-bottom: 9px; }
    .ve-grilla tbody.ve-par tr:first-child td { padding-top: 7px; }
    .ve-grilla tbody.ve-par + tbody.ve-par tr:first-child td { border-top: 2px solid var(--color-borde); }
    .ve-grilla tbody[hidden] { display: none; }
    .ve-grilla td.num { text-align: right; font-variant-numeric: tabular-nums; }
    .ve-grilla td.cuit, .ve-grilla td.comp { font-family: Consolas, 'Cascadia Mono', monospace; font-size: 13px; font-variant-numeric: tabular-nums; }
    .ve-grilla td.origen, .ve-grilla td.op { font-size: 11px; font-weight: 700; }
    .ve-grilla td.op { color: var(--color-tenue); }
    .ve-grilla td.origen-arca { color: #1b2f57; }
    .ve-grilla td.origen-xubio { color: #217346; }
    .ve-grilla td.marca.error { background: var(--color-error-suave); box-shadow: inset 0 0 0 1.5px #c53030; }
    .ve-grilla td.marca.ok { background: var(--color-ok-suave); box-shadow: inset 0 0 0 1.5px var(--color-ok); }
    .ve-grilla td.marca.aviso { background: var(--color-aviso-suave); }
    /* La corrección en una sola línea (el importe con su diferencia incluido). */
    .ve-grilla td.corr { white-space: nowrap; text-overflow: clip; vertical-align: middle; background: var(--color-error-suave); border-left: 1px solid var(--color-borde); font-size: 12.5px; font-weight: 600; line-height: 1.9; }
    .ve-corr-et { color: var(--color-suave); }
    .ve-valor { display: inline-block; padding: 0 6px; border-radius: 4px; color: #fff; font-weight: 700; font-size: 12px; line-height: 1.6; white-space: nowrap; }
    .ve-valor-error { background: #c53030; }
    .ve-valor-ok { background: var(--color-ok); }
    .ve-flecha { font-weight: 800; color: var(--color-suave); }
    .ve-diferencia { color: var(--color-tenue); font-weight: 600; white-space: nowrap; }
    .ve-nota { display: inline-block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; vertical-align: middle; font-size: 12.5px; font-weight: 700; padding: 2px 10px; border-radius: 999px; }
    .ve-nota-neutro { background: var(--color-panel-alt); color: var(--color-suave); }
    .ve-nota-azul { background: var(--color-info-suave); color: var(--color-acento-texto); }
    .letra { display: inline-block; min-width: 16px; text-align: center; border-radius: 3px; color: #fff; font-weight: 700; padding: 0 3px; }
    .letra-error { background: #c53030; }
    .letra-ok { background: var(--color-ok); }

    /* Ventanas medianas: en la tabla de errores (con «Corrección en Xubio») la CUIT
       cede su lugar a la razón social (está en el Excel). */
    @media (max-width: 1100px) {
      .ve-grilla table.con-corr col.c-cuit { width: 0; }
      .ve-grilla table.con-corr td.cuit, .ve-grilla table.con-corr th.h-cuit { padding: 0; }
    }

    @media (max-width: 720px) {
      .ve-popup .swal2-html-container { padding: 12px 12px 14px; }
      .ve-popup .swal2-title { padding: 18px 64px 12px 16px; font-size: 1.25em; }
      .ve-popup .swal2-actions { padding: 12px 16px; }
      .ve-popup .swal2-confirm { width: 100%; }
      .ve-barra { top: -12px; margin: 0 -12px 12px; padding: 8px 12px; }
      .ve-chip { min-height: 44px; }
      .ve-kpi, .ve-kpi-mods { flex-direction: column; }
      .ve-kpi-cab { flex-basis: auto; padding-bottom: 4px; }
      .ve-kpi-mod { padding-block: 8px; border-left: 0; }
      .ve-kpi-cab[hidden] + .ve-kpi-mods > .ve-kpi-mod + .ve-kpi-mod { border-top: 1px solid var(--color-borde); }
      .ve-error summary { flex-wrap: wrap; padding: 12px; }
      .ve-cab { flex-basis: 100%; }
      .ve-plegar { margin-left: -8px; }
      .ve-cuerpo { padding: 0 12px 12px; }
      .ve-acc { position: static; margin-inline: -12px; padding-inline: 12px; }
      .ve-acciones, .ve-op-acciones > [data-op-mail] { justify-content: flex-start; margin-left: 0; }
      /* En pantallas angostas la CUIT cede su lugar (está en el Excel de la auditoría). */
      .ve-grilla col.c-cuit { width: 0; }
      .ve-grilla td.cuit, .ve-grilla th.h-cuit { padding: 0; }
      /* En el celular no entra en una línea: ahí sí se parte. */
      .ve-grilla col.c-corr, .ve-grilla col.c-corr-ancha { width: 150px; }
      .ve-grilla td.corr { white-space: normal; }
    }
  </style>`;
