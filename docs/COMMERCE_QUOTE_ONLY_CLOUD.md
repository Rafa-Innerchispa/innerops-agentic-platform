# Commerce cloud: perfil público de solo cotización

El catálogo actual no autoriza vender Access One por Stripe: su SKU pertenece a
PC Doctor, es `quote_only`, tiene precio TBD y exige aprobación. El propietario
confirmó el 10 diciembre 2026 que la oferta futura será mensual y requiere definir
capacidad, módulos e instalación separada. No convertir ese SKU ni el contrato de
Baires en una suscripción LLC sin aprobar la oferta.

`inneros_commerce.production_app` expone solamente health, plane y catálogo
público. Rechaza todos los POST, las rutas administrativas, pedidos,
entitlements, documentación OpenAPI y filtros que permiten consultar borradores.
Los pagos permanecen desactivados tras reinicio. No hay un flag de frontend que
abra esa frontera; el checkout requiere terminar el endurecimiento existente de
`ops_adcee039d32d`, autenticación y aislamiento, test/live y billing recurrente.
`staging_app` y el motor de pagos no se modifican con este cambio.

El contenedor usa su propia SQLite en `/data/commerce.db`, un usuario sin root,
dependencias mínimas y límites de 256 MiB / 0,5 CPU. No monta las bases, secretos,
redes de dispositivos o código de Access One. CORS admite las tres marcas y sus
variantes www. Localhost se habilita solo mediante el entorno explícito.

El puerto del compose queda en loopback. Para un ingreso Docker existente se
puede asociar el contenedor a la red del proxy con un alias dedicado y enrutar
únicamente `/api/commerce` y `/api/commerce/*`. Guardar y validar el Caddyfile,
usar recarga en caliente y comparar health, SHA y recursos de Baires antes y
después. No reemplazar el vhost ni reiniciar la aplicación o el Gateway.

El catálogo canónico y sus 238 SKU permanecen íntegros. No hay llaves Stripe en la
imagen, el repositorio o la web. La cuenta Stripe conectada está accesible en test;
la consulta no acredita credenciales backend, webhook o cobro live. En esta fase
no se debe registrar un webhook hacia la ruta que aún rechaza mutaciones.

## Criterios de verificación

- GET health/plane/público con respuesta esperada.
- CORS permitido para los seis orígenes, rechazado para terceros.
- POST de pedido, pago, webhook y emergencia rechazados.
- Órdenes, entitlements y catálogo privado inaccesibles sin filtrar por navegador.
- Estado de pagos desactivado y persistencia tras reinicio del contenedor Commerce.
- SHA y estado de la app Access One conservados.

Pruebas: `platform/tests/test_commerce_production_gateway.py` y las regresiones
existentes `test_commerce_*`. El flujo real de suscripción, renovaciones,
cancelaciones, fallos de pago e impuestos continúa pendiente, y no se certifica
por el despliegue de un catálogo.
