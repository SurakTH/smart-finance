# GitHub CI/CD

## Deploy อัตโนมัติบน Ubuntu หรือ VPS

หลังเปิดใช้: push main → ทดสอบบน GitHub → publish images → runner บน Ubuntu ดึง images ของ commit เดียวกัน → สำรองฐานข้อมูล → migrate/เปิดแอป → ตรวจ health ไม่ build บน server และไม่ต้อง pull เอง ไม่มีการเปิด SSH จากอินเทอร์เน็ต; runner เป็นตัวเชื่อมออกไป GitHub

1. เปิด repo → Settings → Actions → Runners → New self-hosted runner → Linux / ARM64 หรือ x64 ตามเครื่อง แล้วคัดลอกคำสั่ง Download และ Configure จาก GitHub ไปรันบน Ubuntu ด้วย user ที่เรียก Docker ได้ เช่น `ubuntu` บน VPS ใช้โฟลเดอร์ runner แยก เช่น `~/actions-runner` ไม่ติดตั้งในโฟลเดอร์แอป เมื่อ Configure ถาม additional labels ให้ใส่ **`smart-finance`** ไม่ต้องส่ง registration token ให้ผู้อื่น
2. ในโฟลเดอร์ runner ที่ Configure เสร็จแล้ว เปิดเป็น service:

   ```sh
   sudo ./svc.sh install "$(whoami)"
   sudo ./svc.sh start
   ```

   ตรวจ GitHub หน้า Runners ให้ขึ้น **Idle** runner นี้มีสิทธิ์ Docker และอ่าน config ของแอปได้ จึงใช้กับ repo ส่วนตัวที่ไว้ใจและเฉพาะ deploy main; verify/PR ยังรันบน GitHub-hosted Ubuntu
3. Repo → Settings → Secrets and variables → Actions → **Variables** → New repository variable เพิ่ม:

   | Name | Value |
   |---|---|
   | `LOCAL_DEPLOY_PATH` | `/home/ubuntu/docker/smart-finance` |
   | `AUTO_DEPLOY` | `true` |
   | `LOCAL_DEPLOY_ARCH` | `arm64` (ค่าเริ่มต้น) หรือ `x64` |

   ใช้ path ของแอปเดิมที่มี `.env` และ compose.yaml; ไม่ใส่ `~` หากใช้ gateway ภายในแอปเป็น Nginx (compose.nginx.yaml) ให้เพิ่ม `LOCAL_DEPLOY_GATEWAY=nginx` ค่าเริ่มต้น `caddy` ตรงกับการติดตั้งเดิม ส่วน Nginx Proxy Manager อีก VM ใช้ค่าเดิมต่อได้ ทั้ง IP, LAN, Tailscale และ HTTPS ใช้ `.env` เดิม ไม่มีการบังคับเปลี่ยน domain/cookie/network
4. ครั้งแรกเลือก Actions → Smart Finance → Run workflow → main → ติ๊ก **deploy** → Run หลังจากนั้น push main ที่ผ่านจะ deploy อัตโนมัติ หาก production environment มี required reviewer จะยังรออนุมัติตามการตั้งค่านั้น

ไม่ต้องสร้าง PAT/SSH secrets: deploy ใช้ GITHUB_TOKEN อายุสั้นพร้อม `packages:read` และเก็บ Docker login ในโฟลเดอร์ชั่วคราว จากนั้นลบทิ้ง หาก private package แจ้ง permission denied ให้ตรวจ package → Settings → Manage Actions access ว่า repo นี้มี read access

Source ของแต่ละ release อยู่ `<LOCAL_DEPLOY_PATH>/releases/<sha>`; `.env` และ backups ยังคงอยู่ที่โฟลเดอร์แอปเดิม ใช้ Compose project `smart-finance` และ volumes เดิม ไม่แก้ checkout เดิมบน server; `<LOCAL_DEPLOY_PATH>/current-commit` บอกเวอร์ชันที่ deploy ผ่าน health แล้ว หาก backup ล้มก่อน migration จะเปิดตัวเขียนข้อมูลเดิมกลับ หาก migrate/health ล้มจะหยุดรายงาน failure และเก็บ backup ไม่ restore/downgrade อัตโนมัติ อาจมี downtime ช่วงอัปเกรด

### สำรองนอกเครื่องและซ้อมกู้คืน

รัน `bash scripts/backup_offsite.sh` จากโฟลเดอร์ release ด้วย Compose project และค่า Compose เดียวกับเครื่องนั้น ตั้ง `SF_BACKUP_MOUNT` เป็นจุด mount ของพื้นที่สำรองบนอีกเครื่อง และ `SF_BACKUP_RECIPIENT` เป็น fingerprint เต็มของ GPG public key ที่นำเข้าไว้ในบัญชีที่รันงาน เก็บ private key บนเครื่องกู้คืน สคริปต์รวม PostgreSQL dump และ `.env` เป็นไฟล์เข้ารหัสก่อนนำเข้าโฟลเดอร์ปลายทาง และส่ง exit status ที่ไม่เป็นศูนย์เมื่อ mount หายหรือสำรองไม่สำเร็จ

ตั้งเวลารันตามจำนวนชั่วโมงของข้อมูลที่ยอมเสียได้ หากใช้ systemd timer ให้ตั้ง `OnFailure=` ของ service ให้เรียกช่องทางแจ้งเตือนของเครื่อง และรัน `bash scripts/check_operations.sh` จากมอนิเตอร์แยกตามรอบเดียวกับที่ใช้ตรวจบริการ ตัวตรวจส่ง exit status ที่ไม่เป็นศูนย์เมื่อไฟล์เข้ารหัสล่าสุดเก่ากว่า `SF_MAX_BACKUP_AGE_MINUTES` (ค่าเริ่มต้น 1,500 นาที) หรือ worker หยุดหรือไม่ healthy Worker ที่อ่านคิวไม่ได้หรือมีงานค้างเกินช่วงที่กำหนดจะหยุดอัปเดต heartbeat ภายใน container

ซ้อมบนเครื่องกู้คืนที่มี Docker project และ volume แยก ใช้ release ที่ตรงกับ dump และคลายไฟล์ด้วย private key ลงในโฟลเดอร์สิทธิ์ `0700` จากนั้นใช้ `python3 scripts/verify_restore.py --dump /secure/drill/database.dump --standalone` ตรวจ migration schema และรายการบัญชีสมดุล สคริปต์กู้ลงฐานข้อมูลชื่อสุ่มและลบเมื่อเสร็จ สำหรับการซ้อมตั้งแอปเต็มชุด ให้กู้ลง PostgreSQL เปล่าของเครื่องกู้คืน ใช้ค่า `ENCRYPTION_KEY` และรหัสฐานข้อมูลจาก `deployment.env` แล้วตรวจการเข้าสู่ระบบ ยอดบัญชี และ export ปิด Telegram และการส่งอีเมลในห้องซ้อม จดเวลาตั้งแต่เริ่มจนเปิดแอปได้ และเวลา backup ล่าสุดเพื่อประเมินข้อมูลที่ต้องนำกลับมาลงซ้ำ

ปิดอัปเดตอัตโนมัติได้โดยเปลี่ยน `AUTO_DEPLOY=false` การตั้ง runner/variables และ deploy จริงบน Ubuntu ต้องทำตามขั้นตอนนี้ก่อน ไม่ได้เปิดไว้โดยอัตโนมัติจากการ push source

## ทางเลือก: CI อัตโนมัติ + อัปเดตด้วย pull

ทุกครั้งที่ push `main` GitHub จะทดสอบให้เอง เมื่อ `verify` ผ่านจึงทำ `publish` เผยแพร่ images ส่วน `deploy` ขึ้น skipped เป็นปกติ เพราะไม่ได้เปิดให้อัปเดต server ทุก push สีเขียวของ Dependabot เป็นงานดูแล dependencies แยกจาก workflow Smart Finance

สำหรับ server ที่เข้าได้ผ่าน LAN/Tailscale และมี Nginx Proxy Manager อยู่คนละ VM ใช้วิธี pull ต่อได้เลย ไม่ต้องเพิ่ม SSH secrets หรือเปิดพอร์ตเข้าบ้านให้ GitHub ตรวจ run ของ commit ที่จะอัปเดตว่า `verify` และ `publish` เป็นสีเขียวก่อน แล้วทำบน server:

```sh
cd ~/my_docker/smart-finance
git pull --ff-only
docker compose build
docker compose stop api worker telegram
sh scripts/backup.sh
docker compose up -d
docker compose ps
```

หยุดตัวเขียนข้อมูลหลัง build เสร็จ เพื่อลดเวลาที่เว็บใช้งานไม่ได้ หาก backup ไม่ผ่านให้หยุดตรวจสาเหตุก่อนสั่ง up ถ้าเปิด Telegram อยู่ ให้เปิดกลับด้วย `docker compose --profile telegram up -d` ใช้ `.env`, Compose project และ volumes เดิมตลอด ถ้าเลือก compose.nginx.yaml อยู่แล้ว ให้ใช้ไฟล์ชุดเดิมกับทุกคำสั่ง ไม่ต้องแก้ Nginx Proxy Manager เมื่ออัปเดตแอป

ขั้นนี้เป็น CI อัตโนมัติพร้อมอัปเดต server ด้วยมือ หากต้องการกด deploy จาก GitHub ให้ทำหัวข้อ SSH ด้านล่าง ซึ่งต้องมีเส้นทางจาก runner ถึง server จริงก่อน

ชุด browser tests เลือก workspace demo อย่างชัดเจน ไม่อาศัยลำดับ workspace ที่ข้ออื่นสร้าง และใช้เขตเวลา Asia/Bangkok; ทดสอบ provider settings ด้วย URL จำลองเฉพาะพื้นที่ของข้อนั้น ไม่เรียก AI ภายนอกเพื่อให้ CI ผ่าน

วางเนื้อหาโฟลเดอร์ `smart-finance` ที่ root ของ repo (`backend/`, `frontend/`, `.github/` อยู่ที่ root) ไม่อัปโหลด `.env`, artifacts, backups, ฐานข้อมูล, node_modules หรือ .venv

## CI และ images

`.github/workflows/pipeline.yml` ทำงานเมื่อ PR, push main (ข้ามอัตโนมัติเมื่อแก้เฉพาะ `docs/**`, `*.md`, `.github/workflows/release.yml`, `LICENSE`) และกด Run workflow:

1. สร้าง secrets ชั่วคราวบน GitHub-hosted Ubuntu runner แล้ว build image ด้วย Docker Buildx GHA cache และเปิด PostgreSQL/Redis/API/worker/web/Nginx ด้วย Docker
2. ทดสอบ deploy helper, PostgreSQL invariants/tenant isolation/migrations, TypeScript และ Next production build
3. สร้างบัญชี demo เฉพาะ runner ใช้ Chrome ที่ติดมากับ Ubuntu 24.04 รัน Playwright desktop/mobile แล้วตรวจ backup/restore ลงฐานชั่วคราว
4. ลบคอนเทนเนอร์/volumes/config/credentials ของ runner ไม่ upload artifacts ที่มีข้อมูลทดสอบ
5. main ที่ผ่านเท่านั้น build และ push `ghcr.io/<owner>/<repo>/backend:<commit-sha>` กับ `.../web:<commit-sha>` เฉพาะสถาปัตยกรรมปลายทาง (`LOCAL_DEPLOY_ARCH` ค่าเริ่มต้น `arm64`) ด้วย Buildx GHA cache เพื่อประหยัด compute โดยใช้ GITHUB_TOKEN ที่มี packages:write เฉพาะงาน build-images และ publish ไม่ใช้ latest ใน production และไม่ส่ง secrets ให้ PR jobs ส่วนการรวม multi-arch (`linux/amd64` + `linux/arm64`) และติด tag `:vX.Y.Z`, `:X.Y.Z`, `:latest` ทำตอน push release tag ผ่าน `.github/workflows/release.yml`

Private repo ต้องมี GitHub Actions quota และอนุญาต package publishing ในบัญชี/องค์กร อาจมีค่าใช้จ่ายตามแพ็กเกจ ตรวจสิทธิ์ Actions/Packages ก่อนใช้งานจริง CI สร้าง images ใหม่หลังผ่านด้วย source SHA เดียวกัน แต่ base image tags ยังไม่ pin digest จึงยังไม่ใช่ reproducible build แบบ bit-for-bit

## เตรียม Ubuntu ครั้งแรก

CD นี้ใช้สำหรับ **อัปเกรดเซิร์ฟเวอร์ที่ติดตั้งและเปิดใช้งานแล้ว** ไม่ติดตั้ง Docker/Nginx/HTTPS/ฐานข้อมูลให้ครั้งแรก:

- ติดตั้ง Docker + Compose และให้ SSH deploy user เรียก Docker ได้ (สิทธิ์ Docker เทียบเท่า root จึงใช้บัญชีที่ควบคุมไว้)
- สร้าง `/opt/smart-finance/releases` และ `/opt/smart-finance/backups` ให้ deploy user เขียนได้
- เก็บ `.env` จริงไว้ `/opt/smart-finance/.env` permission 0600 พร้อม APP_ORIGIN=https://โดเมนจริง, COOKIE_SECURE=true, BIND_ADDRESS=127.0.0.1 และ secrets เดิม **ห้ามสร้าง ENCRYPTION_KEY/POSTGRES_PASSWORD ใหม่เวลา deploy**
- เปิด stack ชื่อ Compose `smart-finance` ตามคู่มือเดิม ให้ postgres/api/web ทำงานและมีฐานข้อมูลที่ migrate แล้ว ใช้ volumes เดิมได้
- Nginx เดิมรับ HTTPS และ proxy ไป localhost:8080 ตาม NGINX.md
- SSH user ต้องเข้าถึง GHCR private images ได้ โดย docker login ghcr.io ด้วย credential ที่มี read:packages บนเซิร์ฟเวอร์ ผ่าน --password-stdin ด้วยตัวเอง ไม่ส่ง credential นี้เข้า workflow
- Runner ต้องเข้าถึง SSH host ได้ หากเซิร์ฟเวอร์เป็น private LAN/Hyper-V ที่ไม่มีเส้นทางจาก GitHub-hosted runner ต้องเตรียม tunnel/VPN หรือ deployment runner ที่ไว้ใจได้ก่อน ไม่ควรรัน PR ที่ไม่ไว้ใจบน production runner

## ตั้ง GitHub Environment และ Secrets

สร้าง environment ชื่อ `production` และจำกัด deployment branches ให้เฉพาะ main ตั้ง required reviewers ถ้าแพ็กเกจรองรับ แล้วใส่ environment secrets:

| Secret | ค่า |
|---|---|
| DEPLOY_HOST | DNS หรือ IPv4 ของ SSH server ไม่มี URL scheme |
| DEPLOY_USER | SSH deploy user |
| DEPLOY_PORT | พอร์ต SSH (เว้นว่างใช้ 22) |
| DEPLOY_SSH_KEY | private SSH key ของ deploy user |
| DEPLOY_KNOWN_HOSTS | known_hosts ที่ตรวจ fingerprint กับเซิร์ฟเวอร์แล้ว รวม [host]:port ถ้าใช้พอร์ตพิเศษ |

ไม่ใช้ StrictHostKeyChecking=no และไม่ใช้ ssh-keyscan จาก runner แล้วเชื่อผลทันที ไม่มี secrets ฐานข้อมูล, SMTP หรือ AI keys ใน GitHub ต้องเก็บอยู่ใน .env เซิร์ฟเวอร์เท่านั้น [วิธีตั้ง Secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets), [ตั้ง Environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

## Deploy

Actions → Smart Finance → Run workflow → เลือก main → เปิด deploy → Run ระบบทดสอบ/publish commit ที่เลือกอีกครั้ง แล้วจึงรอ production protection และ SSH deploy:

- ส่งเฉพาะ source จาก git archive ของ commit ที่ทดสอบไป `/opt/smart-finance/releases/<sha>` ไม่มี working files/.env/ข้อมูลทดสอบติดไป
- เชื่อม .env และ backups จาก root, ล็อกไม่ให้ deploy พร้อมกัน, pull images ของ SHA เดียวกัน
- หยุด API/worker และ Telegram ถ้ารันอยู่ก่อน backup เพื่อพักการเขียน สำรองฐานข้อมูลก่อน migration แล้วเปิด stack จาก images โดยไม่ build บนเซิร์ฟเวอร์
- เปิด Telegram กลับถ้าเคยรันอยู่ ตรวจ health ของ API และเว็บ แล้วบันทึก SHA ลง current-commit

GitHub Actions สร้าง images บน runner ของแต่ละสถาปัตยกรรม แล้วเผยแพร่ทั้ง `linux/amd64` และ `linux/arm64` ใต้ tag ของ commit เดียวกัน Docker บนเซิร์ฟเวอร์จะเลือก image ที่ตรงกับเครื่อง

ไม่มีการ deploy อัตโนมัติทุก push; ไม่มี SSH action จาก third party และไม่แก้ Nginx/ใบรับรองของ host การจัดการ Secrets/Environment และการเชื่อมเซิร์ฟเวอร์จริงต้องตั้งเองก่อน CD ทำงานได้

## ถ้า deploy ล้มเหลว

ระบบไม่ลบ volumes/ฐานข้อมูล/backup ไม่ auto-downgrade schema และไม่ auto-restore เพราะอาจทำให้ข้อมูลที่เพิ่งบันทึกหาย `current-commit` เปลี่ยนเมื่อ health ผ่านเท่านั้น แต่ไม่ใช่ตัวจัดการ traffic หรือ atomic rollout หาก migrate/health ล้มเหลวให้ตรวจ stack และเลือกกลับ images เดิมเฉพาะเมื่อ schema compatible หรือ restore backup ตามแผน downtime ที่ตรวจแล้ว อาจมี downtime ระหว่างอัปเกรด ยังไม่ใช่ blue/green deployment

แนะนำ branch protection ให้ main ต้องผ่าน verify ก่อน merge และใช้ Dependabot ที่แนบมาเพื่อติดตาม Actions updates
