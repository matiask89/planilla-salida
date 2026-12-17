# Planilla de salida automática

**Cómo funciona:** el script (`generar_planilla.py`) corre en GitHub Actions, pero **no** usa el cron de GitHub,
que puede atrasarse más de 1 hora. Lo dispara a la hora exacta un servicio externo gratuito llamando a la
API de GitHub. Ese disparo (`workflow_dispatch`) no pasa por la cola de los cron, así que el workflow arranca enseguida.

Recomendado: usá **los dos disparadores** (A y B). Si los dos funcionan, la planilla **no** se duplica:
el script primero revisa "Mis planillas del día" y, si ya está, solo baja el PDF.

| | A. cron-job.org | B. Cloudflare Worker |
|---|---|---|
| Costo | Gratis | Gratis |
| Configuración | 5 min, sin código, desde la web | 15 min, hay que copiar un script |
| Verifica que GitHub arrancó y reintenta | No (solo avisa si la API falla) | Sí |
| Hora sugerida | 12:50 hs | 13:05 hs (respaldo) |

---

## 1. Repositorio y secretos (una sola vez)
1. En https://github.com: **New repository** → `planilla-salida` → **Private** → *Create*.
2. **Add file → Upload files**: subí `generar_planilla.py`, `requirements.txt`, `README.md` y creá
   `.github/workflows/planilla-salida.yml` (si Windows no muestra la carpeta `.github`, usá
   **Add file → Create new file**, escribí esa ruta como nombre y pegá el contenido).
3. **Settings → Secrets and variables → Actions → New repository secret**:
   - `PORTAL_CUIL`: tu CUIL sin guiones
   - `PORTAL_PASSWORD`: tu contraseña del portal
   - (opcional) `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` para recibir el aviso y el PDF en el celular:
     en Telegram, hablale a **@BotFather** → `/newbot` → copiá el token. Mandale un mensaje a tu bot y abrí
     `https://api.telegram.org/bot<TOKEN>/getUpdates` para ver tu `chat.id`.
4. Probá: **Actions → Planilla de salida → Run workflow**. En ~2 min tiene que quedar en verde, con el PDF en *Artifacts*.

## 2. Token para disparar el workflow desde afuera
GitHub → tu foto → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:
- **Expiration:** la más larga que te deje. Agendá renovarlo antes de que venza: si vence, los disparos fallan y te avisan.
- **Repository access:** *Only select repositories* → `planilla-salida`
- **Permissions → Repository permissions → Actions:** *Read and write* (no hace falta nada más)
- Copiá el token (empieza con `github_pat_...`). Con este permiso solo puede correr o pausar los workflows de ese repo.

## 3A. Disparador con cron-job.org (sin código)
1. Creá una cuenta gratis en https://cron-job.org → **Create cronjob**.
2. **URL:**
   `https://api.github.com/repos/TU_USUARIO/planilla-salida/actions/workflows/planilla-salida.yml/dispatches`
3. **Schedule → Custom:** días lunes a viernes, hora **12:50**. Zona horaria: **America/Argentina/Buenos_Aires**
   (está en la configuración de la cuenta o del job).
4. Pestaña **Advanced**:
   - **Request method:** `POST`
   - **Headers:**
     - `Authorization`: `Bearer github_pat_...` (tu token)
     - `Accept`: `application/vnd.github+json`
     - `X-GitHub-Api-Version`: `2022-11-28`
     - `Content-Type`: `application/json`
   - **Request body:** `{"ref":"main"}`
5. **Notifications:** activá *notify on failure*. La API responde **204** cuando todo está bien; cualquier otra respuesta te llega por mail.
6. Guardá y usá **Test run**: en GitHub → Actions tiene que aparecer una corrida nueva en segundos.

## 3B. Disparador con Cloudflare Worker (con verificación y reintento)
El Worker dispara el workflow, espera hasta 2 minutos a que GitHub lo arranque y, si no arrancó, reintenta una vez y te avisa por Telegram.

**Desde la web (sin instalar nada):**
1. Cuenta gratis en https://dash.cloudflare.com → **Workers & Pages → Create → Create Worker** →
   nombre `planilla-salida-trigger` → *Deploy*.
2. **Edit code** → borrá todo, pegá el contenido de `cloudflare-worker/worker.js` → *Deploy*.
3. **Settings → Variables and Secrets**:
   - `GITHUB_TOKEN`, tipo **Secret**: tu token `github_pat_...`
   - `GITHUB_REPO`, tipo Text: `TU_USUARIO/planilla-salida`
   - (opcional) `TELEGRAM_BOT_TOKEN` (Secret) y `TELEGRAM_CHAT_ID` (Text)
4. **Settings → Triggers → Cron Triggers → Add:** `5 16 * * 1-5` (es UTC: 16:05 UTC = **13:05 hs Argentina**, lunes a viernes).
5. Prueba: abrí `https://planilla-salida-trigger.<tu-subdominio>.workers.dev/?probar=1`. Tiene que responder `ok`
   y aparecer una corrida en GitHub Actions. Es un disparo real, pero no duplica la planilla.

*(Con la línea de comandos: en `cloudflare-worker/` editá `wrangler.toml`, después corré
`npx wrangler secret put GITHUB_TOKEN` y `npx wrangler deploy`.)*

---

## Qué te llega cada día
- ✅ Telegram con el PDF: "Planilla de salida del DD/MM generada (N personas)".
- ❌ Si falla el login o el portal: aviso por Telegram + mail de GitHub, con una captura `error.png` en *Artifacts*.
- Si falla el disparo: mail de cron-job.org y/o aviso por Telegram del Worker.

## Tené en cuenta
- **Feriados:** se dispara igual; si el portal no deja, te avisa y no pasa nada.
- **Si cambiás la contraseña del portal:** actualizá el secreto `PORTAL_PASSWORD`.
- **Bloqueo desde el exterior:** los servidores de GitHub están en EE.UU. Si la primera prueba falla en el login
  (ver `error.png`), puede ser que el portal bloquee IPs de afuera o pida captcha. En ese caso los disparadores no
  sirven y conviene correr el script en una PC en Argentina con el Programador de tareas de Windows.
- **Otro organismo o turno:** en el workflow agregá al bloque `env:` `ORGANISMO`, `TURNO` o `TIPO` con el texto exacto del portal.
