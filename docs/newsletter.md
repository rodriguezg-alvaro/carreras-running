# Newsletter pública

Cualquiera puede apuntarse desde la web para recibir cada semana las carreras nuevas de su región.

## Dónde están los datos

- **Los emails se guardan en [Buttondown](https://buttondown.com)**, nunca en este repositorio: es público y serían datos personales.
- La web solo tiene un formulario que envía el email a Buttondown. GitHub Pages no guarda nada.
- Cada suscriptor lleva su región en el campo `metadata.region` (el formulario lo rellena según la región que esté viendo). El envío de cada región se filtra por ese campo.
- Buttondown se encarga de la doble confirmación (*double opt-in*), del enlace de baja en cada email y del registro del consentimiento.

Se eligió Buttondown porque su API está incluida en el plan gratuito (hasta 100 suscriptores, a fecha de diciembre de 2026). Las etiquetas (*tags*) son de pago, por eso la región va en `metadata` y no en una etiqueta.

## Puesta en marcha (una sola vez)

1. **Crear la cuenta** en Buttondown. El nombre de usuario aparece en la URL pública de la newsletter (`buttondown.com/<usuario>`).
2. En Settings, comprobar que la **doble confirmación** está activada, y poner el nombre y la dirección de respuesta de la newsletter. Las solicitudes de acceso o borrado llegan respondiendo a un email.
3. **Activar el formulario de la web**: en `site/index.html`, poner el usuario en `NEWSLETTER_USERNAME` (hecho: `newsletter_carreras`). Mientras esté vacío, el formulario sale desactivado con el texto «Muy pronto». El nombre de usuario no es secreto.
4. Comprobar en Settings → Embedding que la dirección del formulario es `https://buttondown.com/api/emails/embed-subscribe/<usuario>` y que el campo del email se llama `email`. Es lo que usa la web; si Buttondown muestra otra cosa, hay que cambiarla en `setupNewsletter()`.
5. **Clave de la API**: crearla en Buttondown (Settings → API) y guardarla en GitHub como *secret* `BUTTONDOWN_API_KEY` (Settings → Secrets and variables → Actions). Nunca en el repositorio.
6. **Modo de envío**: por defecto el workflow crea cada newsletter como **borrador** en Buttondown, para revisarla y enviarla a mano. Cuando todo esté bien, crear la *variable* `NEWSLETTER_STATUS` = `about_to_send` y se enviará sola cada lunes. En ese modo el código añade la cabecera `X-Buttondown-Live-Dangerously: true`, que Buttondown exige para enviar por la API (si falta, responde 400 `sending_requires_confirmation`).

## Cómo funciona cada semana

En el job «Newsletters y resumen» de `weekly.yml`, para cada provincia que acaba de salir (`carreras.weekly notify`):

- `python -m carreras.newsletter --region <región>` prepara un email con el mismo estilo que el del propietario, pero más corto. Tiene tres secciones:
  1. **Carreras nuevas**: las nuevas y activas de esa región en los últimos 7 días, de la más cercana a la más lejana. Salen como mucho 10 y el resto se enlaza a la web.
  2. **Esta semana**: las que se corren en los 7 días que empiezan el lunes del envío, como mucho 10. Si hay más, salen primero las de 5K, 10K, media y maratón (en orden de fecha), como en el email del propietario. Las que además son nuevas llevan la etiqueta «Nueva».
  3. **Atento a estas**: carreras futuras que ya estaban y esta semana se cancelan, cambian de fecha o abren inscripción, como mucho 10 y en ese orden de importancia: si hay más, se recortan primero las inscripciones. Cada grupo indica cuántas salen de cuántas («7 de 9»). Si no hay ninguna, la sección no sale. El resto de cambios (fusiones, fuentes que dejan de verlas…) solo van al email del propietario.
- Si las tres secciones están vacías, no se crea nada.
- El cuerpo va en HTML con estilos en línea y empieza por `<!-- buttondown-editor-mode: fancy -->`, para que Buttondown no lo pase por Markdown. Buttondown lo mete en su plantilla, que añade el enlace de baja. El aspecto de esa plantilla (cabecera y pie) se cambia en Buttondown: Settings → Email.
- Crea el email en Buttondown con la API (`POST /v1/emails`, versión fijada `2026-11-10`), filtrado a `subscriber.metadata.region = <región>`.
- Cada email lleva un `slug` por región y semana (`comunidad-de-madrid-2026-s51`). `data/weekly.json` apunta las que ya han salido y, además, Buttondown rechaza un duplicado de la misma semana, así que no se envía dos veces. Si falla, se reintenta una vez y el problema sale en el email resumen.
- Vista previa en local: `python -m carreras.newsletter --region <región> --dry-run`.

## Privacidad

La política está en `site/privacidad.html`. El formulario exige marcar la casilla de consentimiento. Si cambia el proveedor o los datos que se guardan, hay que actualizar esa página.
