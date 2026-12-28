# ลำดับส่งมอบ Smart Finance

## สถานะรุ่นปัจจุบัน (`v0.3.5`)

- ระบบบัญชี double-entry, **CSV / XLSX / PDF statement import**, งบ, เป้าหมาย, รายการประจำ, ผู้ใช้และ workspace, **2FA/TOTP + recovery codes + remote session & Telegram revocation**, email verification/recovery (SMTP แบบเลือกเปิด), **Web Chat (`ChatDraftCard` + Inline Quick-Edit + quick-reply chips + dual-channel live streaming + optional collapsible Thinking)**, **Telegram Pro (native `/` command menu, SQL instant views, HTML formatting + progress bars, live streaming + stop button, document image upload, Inbox approval & inline keyboards)** และ AI Inbox พร้อมใช้งานตามขอบเขตใน [คู่มือ](README.md)
- **v0.2.0 Hybrid AI Harness Overhaul**: รองรับ `harness_profile` (`auto | standard | compact`), parallel read tools + KV-cache-safe prefix (`standard`), non-duplicated JSON-schema fallback (`compact`), 7 ความสามารถบัญชีใหม่ (`as_of`, `insights`, `calculate`, `reverse`/cross-kind edits, `allocate_goal`/`edit_recurring`, `opening`, AI Inbox actions, CSV reconciliation), Redis `BLPOP` wakeup และ room/job-level advisory locks พร้อม atomic commit fence
- **v0.2.1 Compact Local Harness Hardening**: Profile-Aware Tiered Trust (`strict_numbers` ใน `compact`), `draft_schema()` hints, `single_item` / `normalize_batch` แบบไม่ขัดแย้ง, context-aware `promises_partial_draft`, `check_missing_description`, state-trap prevention, non-downgrading `receipt_reader` retry, fallback prompt sync, `ai_sandbox` production catalog, และซิงค์เอกสารทั้งชุด พร้อมผลทดสอบจริงบน `gemma4:e4b`, `Qwen3.5-9B-Uncensored-Aggressive`, และ `gemma4:26b` ดู [SMALL_MODELS.md](SMALL_MODELS.md)
- Shared AI connections เปิดใช้งานแล้ว เชื่อมหลายโมเดลและหลายงานจาก URL/คีย์ชุดเดียว เก็บผล probe ใน session ของหน้าเว็บ ดู [ศูนย์ตั้งค่า AI](AI_SETTINGS_HUB.md)
- **v0.3.0 Telegram Pro UX, Mobile Chat Fix, Quick-Edit & Multi-Format Statements**: ลงทะเบียน 11 คำสั่ง `/` บน Telegram พร้อม SQL views, HTML formatting + progress bars, live streaming + ปุ่มหยุด, document image uploads และอนุมัติ AI Inbox; แก้บั๊กคีย์บอร์ด Web Chat บน iOS/Android ด้วย `visualViewport` pin + auto-compact chrome; เพิ่ม Inline Quick-Edit และลบรายการย่อยบน `ChatDraftCard`; รองรับนำเข้า statement แบบ `.xlsx` (auto-pick sheet, zip-bomb guard) และ `.pdf` (รองรับรหัสผ่าน, ข้ามหน้า, กัน PDF สแกน) โดยไม่ต้องมี DB migration ใหม่
- **v0.3.1 Smooth AI Streaming, Collapsible Thinking, Smart Guardrails & Extended Timeouts**: แยกช่อง stream วิธีคิด (`thought`) ออกจากคำตอบจริง (`delta`) พร้อมตัวกันเศษแท็ก `<think>`/`<thinking>`/`<thought>`/`<|channel>thought`/orphan `</think>` และกล่องพับ "ดูวิธีคิด" + ปุ่มเปิด/ปิดบน Web Chat; แก้แถบสถานะซ้ำและ preamble ค้าง; อัปเกรด `strict_numbers` เป็น Smart Guardrail ที่กันสตางค์ผิด 100 เท่า/ยอดบัญชีผิดแต่ยอมให้ใส่ตัวเลขคำแนะนำ/เป้าหมายและปัดเศษ; แก้ false positive ของ `claims_execution`/`claims_review`; เก็บคำตอบบางส่วนพร้อมหมายเหตุเมื่อชน `output_limit`/timeout; ขยายเพดาน timeout เป็น `300s` (รวมงานสูงสุด `600s` / worker `720s` / Telegram watcher `600s`); และเก็บงาน Telegram `<think>` stripping + diagnostics whitelist
- **v0.3.2 Deep Audit Hardening, Concurrency Stability & Surgical Frontend Refactor**: ปิด `/docs` และ `/openapi.json` โดยค่าเริ่มต้น (`ENABLE_API_DOCS=false`), เพิ่ม CSP/Permissions-Policy, `X-Frame-Options: DENY` ไม่ซ้ำทุก gateway, แคบ `TRUSTED_PROXY_IPS`, นโยบายปลายทาง AI แบบ `AI_PRIVATE_ENDPOINTS=auto|allow|strict` + `AI_ALLOWED_HOSTS` + กัน NAT64, เพิกถอน Telegram links อัตโนมัติเมื่อรีเซ็ตรหัสผ่านและเลือกเพิกถอนได้ใน Account Security, เพิ่ม `defusedxml` + zip-bomb stream counting + killable subprocess (`spawn`, `Semaphore(2)`, 25s timeout) สำหรับ PDF/XLSX + batched `duplicates_batch()`, เพิ่ม migrations ย้อนกลับได้ 2 ตัว (`ai_epoch_room_isolation` และ `v032_indexes_and_guards` 17 indexes ข้าม 12 ตาราง + แก้ `xid` guard), คง PostgreSQL `IDLE` ระหว่าง LLM I/O, singleton `_StopDispatcher` + `_StreamHub` SSE Multiplexer (`MAX_SSE_PER_USER=8`), เคลียร์ `Proposal.attachment_id` เก่า >30 วันและ orphan `Attachment` blobs, ยกระดับ Telegram async/HTML/streaming/heartbeat, ปรับโครงสร้าง Frontend (`(app)/layout.tsx`, `not-found.tsx`, ย้ายทุก component เข้า `lib/api.ts`/`lib/format.ts`, `TransactionDialog`, `ChatComposer`) และอัปเกรด Offline Vault เป็น PBKDF2 600k + non-extractable `CryptoKey` + auto-lock 10 นาที + cross-tab `vaultEpoch` + SW `sf-public-v6`, พร้อมแยก Docker network (`edge`/`internal`), resource limits, `pg_restore --list` และ `BACKUP_RETENTION_DAYS=14`
- **v0.3.3 Public Open-Source Release & Decoupled Deployment**: เพิ่ม MIT License, แยก self-hosted runner และ SSH deploy ออกจาก Public CI workflows ไปยัง Private Ops Repo ที่รับสัญญาณ `repository_dispatch` (`release-published`) เมื่อออก tag, รองรับ `DEPLOY_IMAGE_REF` ใน `scripts/deploy_local.py`, และเปิด Public multi-arch GHCR images (`:v0.3.3`)
- **v0.3.4 Standalone Docker Compose, Env Hardening & Docs Refresh**: เพิ่ม `deploy/docker-compose.standalone.yml` (inline Caddyfile `configs:` ไม่ต้อง `git clone` รองรับ Portainer/Dockge) พร้อมคู่มือ Docker Compose แบบครบวงจรใน `README.md`, จัดหมวด `.env.example` (`SF_IMAGE_TAG`, `APP_DOMAIN`), ให้ `scripts/configure.py` สุ่ม `REDIS_PASSWORD` อัตโนมัติ, ปรับ default `TRUSTED_PROXY_IPS` ใน `backend/Dockerfile`, แก้ `REDISCLI_AUTH` ใน CI, และ sync เวอร์ชันแอปเป็น `0.3.4`
- **v0.3.5 UI Polish (`ChatDraftCard`, `276px` Sidebar, `AI Inbox` UX & Service Pinning)**: แก้บั๊กแถว `ChatDraftCard` สูง 140px พร้อมแยกสี badge และจัดกลุ่มขวา (`tabular-nums`), ขยายแท็บข้างหน้าการเงินเป็น `276px` เท่าหน้าแชท AI, ปรับหน้า AI Inbox ให้กระชับพร้อม Dropzone (Desktop ข้างช่องพิมพ์ / Mobile แถบเตี้ย `54px`), วางรูป `⌘V`/`Ctrl+V` ได้ทั้งหน้า, กด `⌘Enter` ส่งได้, แก้ไอคอน Search ลอย, และเพิ่มปักหมุดบริการขึ้นหมวด "ปักหมุดไว้" ในหน้า `/services` (เก็บใน `localStorage`)
- CI ทดสอบ backend และ browser พร้อม backup/restore, ตรวจ standalone Compose และเผยแพร่ multi-arch AMD64/ARM64 public GHCR images (`:v0.3.5`, `:0.3.5`, `:latest`)
- งานต่อที่ยังเปิดอยู่ ได้แก่ ประวัติ AI probe แบบถาวร และระบบแจ้งเตือนเชิงรุก (Proactive Alerts / Digest) บน Telegram (ทั้ง Inline Quick-Edit บน `ChatDraftCard`, Statement Import แบบ `.xlsx`/`.pdf` และ Telegram Pro UX ทำเสร็จแล้วในโค้ดปัจจุบัน)

## บันทึกส่งมอบย้อนหลัง

สถานะและลำดับ milestone ด้านล่างเป็นของช่วงเวลาที่ระบุ

แบ่งสถานะปัจจุบันเป็น 4 ขั้นเพื่อให้ติดตามง่าย ไม่ได้หมายความว่าฟีเจอร์ทั้งหมดตามแผนแรกเสร็จแล้ว

| ขั้น | งาน | สถานะ ณ 11 ตุลาคม 2026 |
|---|---|---|
| 1 — MVP แกนการเงิน | Docker, login, workspace isolation, double-entry, บัญชี/หมวดหมู่, รายการเงิน, dashboard, Inbox manual confirm, chat ข้อความ, provider management, Telegram linking/capture | เสร็จในขอบเขต MVP; integration จริงยังต้องตรวจขั้น 4 |
| 2 — รูปใน Web Chat | เลือกรูป/preview/นำออก, ส่งพร้อมข้อความ, ประวัติรูป, คิวอ่านภาพตาม privacy, สนทนา/ถามข้อมูลต่อ/ทวนและยืนยันรูปในแชท, กันรูปซ้ำ, tests | เสร็จและทดสอบกับ mock; provider vision จริงยังต้องตรวจขั้น 4 |
| 3 — ระบบใช้งานระยะยาว | จัดการสมาชิก/invites, reversal/correction พร้อม audit trail, budgets, เป้าหมายออม, รายการประจำ, export, Incognito/retention, chat streaming/search, PWA offline, ยืนยันอีเมล/กู้รหัสผ่าน, 2FA/อุปกรณ์ | เริ่มแล้ว: ค้นหา/กรองช่วงวัน/แบ่งหน้า, dashboard รายเดือน, chat รายงานจากข้อมูลจริง, บริการทั้งหมด, แยกบัญชี/หมวดหมู่, งบประมาณรายเดือน/แชทอ่านงบ และ correction/reversal พร้อม audit trail ส่งออก CSV รายการ/ประวัติ เป้าหมายออมพร้อมประวัติการจัดสรร รายการประจำที่รอยืนยันใน Inbox สมาชิก/คำเชิญพร้อมประวัติ และแชทชั่วคราว/อายุประวัติรายบุคคล และค้นหา/เปลี่ยนชื่อแชท ตั้งค่าบัญชีผู้ใช้ และแชททยอยตอบ พร้อมแผน AI จัดการบัญชี/หมวด/งบ/เป้าออม/รายการประจำสูงสุด10ขั้นตอน ยืนยันครั้งเดียว/atomic/ประวัติงานถาวร และคุยทั่วไปผ่าน Chat model/vision/Thinking ต่อโมเดล และบันทึก/แก้รายการด้วยภาษาธรรมชาติ/คำขอระบุช่องและพิมพ์แค่ “ยืนยัน” และยืนยันอีเมล/กู้รหัสผ่านผ่าน SMTP เสร็จ; ส่วนที่เหลือยังไม่เสร็จ |
| 4 — ยืนยันบนเครื่องปลายทาง | Ubuntu/Hyper-V, domain/HTTPS, backup schedule/restore drill, provider vision และ Ollama จริง, Telegram token จริง, load/security checks | Docker/backup restore ในเครื่องพัฒนาผ่านแล้ว; ยังไม่ได้ตรวจเครื่องปลายทางและบริการจริง |

**จุดปัจจุบัน: ขั้น 1–2 เสร็จในขอบเขต MVP → อยู่ระหว่างขั้น 3** correction/reversal พร้อมประวัติ ส่งออก CSV เป้าหมายออม รายการประจำ และสมาชิก/คำเชิญเสร็จแล้ว เพิ่มสมัครบัญชีผ่านเว็บโดยเปิด–ปิดด้วย ALLOW_REGISTRATION (ค่าเริ่มต้นปิด) พร้อม workspace ส่วนตัวแล้ว เพิ่มหน้าจัดการพื้นที่ เปลี่ยนชื่อ/เก็บเข้าคลัง/กู้คืน/ลบพื้นที่เริ่มต้นว่าง และรหัสชวนเพื่อนสร้างบัญชีส่วนตัวแยกกันแล้ว เพิ่มแชทชั่วคราว 24 ชม., retention 7/30/90 วัน และค้นหา/เปลี่ยนชื่อแชทแล้ว เพิ่มตั้งชื่อผู้ใช้และเปลี่ยนรหัสพร้อมเพิกถอนเซสชันแล้ว เพิ่มแชทแบบทยอยตอบพร้อมตรวจสิทธิ์และ fallback แล้ว เพิ่มบันทึก/แก้รายการผ่านแชท โดยทวนก่อน/หลังและรอข้อความยืนยันรหัสแล้ว รองรับภาษาธรรมชาติที่ตรวจด้วยกฎและถามข้อมูลเพิ่ม ยังไม่รองรับทุกสำนวนหรือการแก้ข้อมูลทุกประเภท เพิ่มเลื่อนโหลดข้อความเก่าต่อเนื่อง แชทภาษาธรรมชาติแบบกฎภาษาไทย ถามข้อมูลที่ขาด/แก้รายการที่ยืนยันล่าสุดในห้อง พร้อมใช้ทวนและยืนยันใน Telegram แล้ว เพิ่ม PWA install prompt และข้อมูล/ร่างออฟไลน์แบบเลือกเก็บและเข้ารหัสแล้ว เพิ่มยืนยันอีเมลและกู้รหัสผ่านผ่าน SMTP แบบเปิดเอง พร้อมคิวเข้ารหัส ลิงก์ใช้ครั้งเดียวและเพิกถอนเซสชันแล้ว งานถัดไปยังมี 2FA/จัดการอุปกรณ์ และการตรวจมือถือจริง/เครื่องปลายทางในขั้น 4; Incognito แบบไม่เขียนดิสก์ยังไม่ได้ทำ

ข้อจำกัดทุกฟีเจอร์และผลตรวจสอบอยู่ใน README และ VERIFICATION.md ตัวเลขบัญชีในภาพทดสอบเป็นข้อมูลสาธิต ไม่ใช่เงินของผู้ใช้ ไม่มีฟังก์ชันเคลื่อนย้ายเงินหรือเชื่อมบัญชีธนาคารจริง


อัปเดต AI: เพิ่ม native tools ค้นหารายการจริงและแก้ด้วยภาษาธรรมชาติ พร้อมถามเมื่อหลายรายการ ทวนก่อน/หลังและรอ “ยืนยัน”; วิเคราะห์รายเดือน/เดือนก่อน/งบจาก backend แล้วเสนอแผนปรับงบพร้อมเหตุผล ตรวจข้อมูลเปลี่ยนก่อนยืนยันแล้ว อยู่ระหว่างขั้น 3 เช่นเดิม ยังต้องตรวจคุณภาพโมเดลจริงและ Telegram native AI ในขั้นถัดไป


แชทใช้ลำดับโมเดล/fallback และ Cloud switch จาก workspace เดียวกันทุกห้องแล้ว ไม่เลือกโหมดรายห้อง ใช้ workspace ที่เลือกจากหน้าการเงินเป็นค่าเริ่มต้น จำเมื่อเปลี่ยนหน้า/รีโหลด และไม่ถามพื้นที่ซ้ำก่อนทำรายการ การแยก tenant และ typed confirmation คงเดิม


อัปเดตชุดรายการ AI: Web Chat เตรียมรายการใหม่สูงสุด10รายการจากข้อความ/รูป ทวนและยืนยันทั้งชุดแบบ atomic แก้ยอด/นำรายการในร่างออกตามหมายเลข ตรวจซ้ำใน workspace จาก ledger ก่อน/หลังทวนแล้ว ลด context และภาพซ้ำ พร้อม parser หลายรายการที่ระบุครบโดยไม่ใช้โมเดล ยังอยู่ขั้น3จาก4: ต้องตรวจโมเดลจริง/ใบเสร็จจริง/Ubuntu ปลายทาง และยังไม่มี multi-correction, Telegram native batch, การกระทบยอดใบแจ้งหนี้ provider หรือ memory summarization


อัปเดตเลขาส่วนตัว: ความจำแยกuser+workspace (บัญชีเริ่มต้น/กฎคำ→หมวด) แก้/ปิด/ล้างในSettingsและสั่งจำผ่านแชทพร้อมทวนยืนยัน; ถามเฉพาะข้อมูลที่ยังขาดและใช้ค่าเริ่มต้นที่เลือก; รายงานแนบการ์ดเปิดรายการต้นทาง; เจ้าของดูคำขอ/tokens/ค่าใช้จ่ายประมาณการแยกโมเดล ตั้งราคาและวงเงินรายเดือนจากเว็บได้แล้ว ครบ4ส่วนในขอบเขตนี้ ยังอยู่ขั้น3จาก4 ความจำไม่ใช่การเรียนรู้ข้อความอิสระอัตโนมัติ ค่าใช้จ่ายไม่ใช่ใบแจ้งหนี้หรือhard billing cap การใช้providerจริงและเครื่องUbuntuปลายทางยังต้องตรวจขั้น4


อัปเดตการอ่านข้อมูล AI: Web Chat เริ่มด้วยบริบทเล็ก ค้นบัญชี/ยอด/หมวด/งบ/เป้า/รายการประจำ/ความชอบตามงาน มี cursor ดูต่อ รายงาน SQL แยกจากdashboard ผลจำกัดขนาดแต่ยอดและfingerprintครบ Cacheเฉพาะงานและindexเพิ่มแล้ว ยังอยู่ขั้น3จาก4 ต้องตรวจคุณภาพtool selectionกับproviderจริงและทดสอบปริมาณข้อมูล/โหลดตามเครื่องปลายทางก่อนอ้างสมรรถนะ

อัปเดตปุ่มหยุด AI และ diagnostics: Web Chat หยุดได้ทั้งรอคิว/คิด/ทยอยตอบ มี durable stop flag และ commit fence กันข้อความหรือ draft มาช้า ตรวจเจ้าของห้องและ workspace ข้อผิดพลาด AI แยกสาเหตุและแนะนำจุดแก้จากหน้าเว็บ พร้อมคง provider fallback ยังอยู่ขั้น 3 จาก 4 การทดสอบ provider/การปิด socket จริงบนเครื่อง Ubuntu และค่าใช้งานจริงยังต้องตรวจขั้น 4; ไม่อ้างว่าปิดงานหรือยกเลิกค่าบริการบน upstream ได้แน่นอน

อัปเดต responsiveness ระหว่าง AI ช้า: อ่าน dashboard/บัญชี/รายการ/แชท/settings จาก committed state ได้โดยไม่รอ workspace write lock; mutation authorization และ ledger guards เดิมคงอยู่ งานเขียนใน workspace เดียวกันยังอาจรอ inference การย้าย inference ออกนอก transaction พร้อม budget reservation/evidence revalidation เป็นงานต่อไป ไม่ได้ทำในแพตช์นี้

แก้ยอดเงินปัจจุบัน/ค้นวน: balances มี SQL summary ครบทุกบัญชีตามตัวกรองโดยไม่ขึ้นกับหน้า แยกสินทรัพย์/หนี้/สุทธิ ค้นชุดเดิมซ้ำหยุดและตอบยอดจริงจาก backend ได้ หากไม่มี summary ให้โมเดลสรุปผลเดิมหนึ่งครั้งโดยไม่มี tools ยังต้องตรวจคุณภาพการเลือก tool กับ Ollama/Gemma ที่ผู้ใช้ตั้งไว้จริง

เพิ่ม AI lab ในศูนย์ตั้งค่า AI แล้ว: 5 โจทย์สังเคราะห์ ใช้ provider จริงตามลำดับหรือเลือกเฉพาะตัว ตรวจ tools/ยอด/ร่างโดยไม่เขียนข้อมูลเงินจริง; owner ดู metadata แชท/ทดสอบ (เวลา tool tokens fallback รหัสปัญหา) ย้อนหลัง 30 วันและล้างได้ ยังอยู่ขั้น 3 จาก 4 การทดสอบนี้ไม่ทดแทนการตรวจ Ollama/Gemma ภาพจริง เครือข่ายและโหลดบน Ubuntu ของผู้ใช้ในขั้น 4

แก้กรณีโมเดลทวนเป็นข้อความแต่ไม่มี action จริง: ตรวจและให้สร้างร่างผ่าน tool ก่อนแสดงการขอยืนยัน กู้ห้องเก่าจากคำขอเดิมโดยต้องทวน/ยืนยันใหม่ เพิ่มความเข้ากันได้ lookup ช่องว่าง/schema แบบ inline และ lab ที่ใช้ fixture/เครื่องมือเหมาะกับโจทย์ พร้อม validation metadata ที่ไม่เก็บ input ยังคงต้องตรวจ Gemma จริงหลังอัปเดต ไม่ถือว่าการทดสอบจำลองรับรองโมเดลทุกคำสั่ง

ปรับโครงสร้าง AI runtime: core tools + โหลดชุดจัดการตามงาน, preflight/error feedback ก่อนเตรียมร่าง, typed clarification state 15 นาทีที่รักษารายการใน batch, canonical cache + คืนผลอ่านเมื่อ retry, เพดาน 8 requests รวม fallback, อ่านบัญชีเฉพาะที่ใช้ และ SSE progress แล้ว รายละเอียดใน AI_RUNTIME.md ยังอยู่ขั้น 3 จาก 4; การแยก inference ออกจาก write transaction และคุณภาพโมเดลจริงยังเป็นงานต่อไป

12 ตุลาคม 2026: แก้ audit ทั้งหกด้าน: grounded answer/scope boundary, กันคำอ้างบันทึกจาก prose และ preview, cache fallback ตามโจทย์, AI Lab ใช้ runtime เดียวกับ synthetic adapter, worker ไม่ถือ workspace write lock ระหว่าง inference พร้อม durable usage reservation/advisory ownership/epoch validation ยังอยู่ขั้น 3 จาก 4 — การรับรอง provider จริงและการขยายภาษาที่รองรับยังต้องตรวจต่อ ไม่ใช้จำนวน unit tests เป็นคะแนนความแม่นยำโมเดล

อัปเดต Telegram (12 ตุลาคม 2026): ข้อความ/รูปพร้อมคำบรรยายใช้ AI Chat runtime, workspace model routing, conversation history และ tools ชุดเดียวกับเว็บแล้ว ทวนและพิมพ์ ยืนยัน ใน Telegram ได้โดยรอส่งทวนครบก่อน มี durable delivery/retry ตรวจสิทธิ์ก่อนส่งและกัน update ซ้ำ Backend 466 tests ผ่าน; ขั้น3/4 ยังต้องตรวจคุณภาพ vision/ภาษาและ delivery กับบริการจริง

อัปเดตบริบทแชท (12 ตุลาคม 2026): Telegram มี /new และ /reset เปิดห้องใหม่ เก็บประวัติเก่า ยกเลิกร่าง/งานค้างและป้องกันคำตอบเก่าสร้างร่างหลัง reset ทั้งเว็บและ Telegram เพิ่มบันทึกย่อแบบ extractive จากข้อความผู้ใช้เก่านอกขอบเขตล่าสุดโดยไม่เรียกโมเดลเพิ่ม ไม่ใช่ semantic summary หรือความจำประวัติทั้งห้อง ยังอยู่ขั้น3/4

อัปเดต audit fixes (14 ตุลาคม 2026): แก้ขอบเขตคำค้น/เดือนย่อในคำตอบ AI เพิ่ม typed renderer สำหรับงบและเปรียบเทียบเดือน พร้อมหมายเลข/วันที่/บัญชีในผลค้น และ durable Telegram delivery สำหรับผล synchronous รวมใบตอบรับยืนยัน ยังอยู่ขั้น3/4 ต้องตรวจ provider/สำนวน/เครือข่ายจริงเพิ่มเติม

อัปเดตภาษา (14 ตุลาคม 2026): เพิ่ม interpret_request ให้โมเดลช่วยตีความเจตนา/วันที่/ตัวกรองผ่าน schema และ backend validation; relative periods, unique partial names, scoped follow-ups และคุยทั่วไปที่กล่าวถึงเดือน ทดสอบรวม531ข้อ ไม่บันทึกอัตโนมัติ ยังอยู่ขั้น3/4 การวัด Qwen/Gemma จริง การขยาย AI Lab ความจำสรุประยะยาว และวิเคราะห์ช่วงอิสระยังเป็นงานถัดไป


อัปเดต 14 ตุลาคม 2026 — Analytics ใน Web/Telegram Chat รองรับช่วงวันที่อิสระสูงสุด366วัน/ช่วง, เปรียบเทียบสองช่วง, แนวโน้มวัน/สัปดาห์/เดือน, ค่าเฉลี่ยต่อวันและต่อรายการ และอันดับหมวด/บัญชี/รายละเอียด SQL รวมครบแล้ว backend อธิบายตัวเลขพร้อมลิงก์หลักฐาน ไม่ยอมรับยอดจาก model prose ยังอยู่ขั้น3จาก4: เพิ่ม regression ของการคำนวณ/tenant/active ledger/ขอบเขต/Telegram แล้ว ต้องตรวจเลือก tool และสำนวนกับ Qwen/Gemma บน server จริงต่อ ยังไม่มี forecast/สาเหตุอัตโนมัติ/หลายสกุลเงินหรือ benchmarkข้อมูลขนาดใหญ่


แก้บัคภาษาพูด 14 ตุลาคม 2026 — เมื่อวานเสียตังกับไรบ้าง/สัปดาห์ที่แล้วใช้ตังไรบ้าง/เดือนนี้ละใช้ตังเท่าไหร่/เมื่อวานมีไรบ้าง มี deterministic read scope ที่ตรวจครบและไม่เสีย model request ส่วนวันอาทิตย์ที่ไม่ชัดถามวันที่และตอบ qualifier ต่อได้ บริบทตัวกรองจริงยังคงอยู่ ไม่สืบทอด q ผิด “ละ ใช้ตัง” รายงาน/การ์ดชนิดเดียวแสดงตามชนิดจริง และสถานะตรวจแผนไม่บอกเหมือนกำลังแก้ข้อมูล ยังอยู่ขั้น3จาก4 รอตรวจบน server หลัง CI/CD รวมกับโมเดลจริง ไม่รับรอง NLP ทุกสำนวนจาก synthetic regressions


อัปเดตสนทนาแบบ model-led — 14 ตุลาคม 2026: ใช้ understand_request ตีความโดยไม่บังคับ user phrase/command format และ respond_finance ให้ AI เรียบเรียงคำตอบด้วย fact slots ที่ backendเติมตัวเลขจริง ซ่อมแผนภายในก่อนถามเพิ่ม คุยแนวคิดการเงินได้ โหลด answer schema หลังมีfacts และซ่อนlegacy parserจากinitialcatalog เพิ่ม AI Lab natural scenario ใช้แต่ข้อมูลสังเคราะห์ ยังคงทวน/ยืนยันทุก mutation และอยู่ขั้น3จาก4: ต้องวัดความเข้าใจ/ความถูกต้องเชิงความหมาย/latencyกับQwen/Gemmaจริง ยังไม่มีsemantic searchทุกคำพ้องหรือการรับรองความถูกต้องทุกประโยคจากmocktests


อัปเดตการอ่านข้อมูลของเลขา AI (14 ตุลาคม 2026): เพิ่ม direct fetch ของยอด/รายการ/งบ/analytics และอ่านหลายชุดเพื่อตอบเป็นภาษาไทยปกติ ไม่บังคับ plan หรือ answer placeholders ผู้ใช้ไม่ต้องพิมพ์ตามformat ตรวจสิทธิ์ user/workspace/private roomที่backendก่อนอ่านทุกครั้ง ข้อมูลการเงินร่วมกันได้เฉพาะworkspaceที่เชิญสมาชิก; personal preferences/chatยังแยกคน ร่างและยืนยันก่อนเขียนเหมือนเดิม ยังอยู่ขั้น3จาก4 ต้องประเมินโมเดลจริงและserver deploymentหลังCIผ่าน


อัปเดต14ตุลาคม2026: แก้ date transport ของ AI ให้ส่งคำวันที่แทนnested period.mode พร้อม source-bound auto recovery และscoped adjacent date-only followups ผ่านbackend754tests ยังอยู่ขั้น3จาก4 ต้องลองQwen/บริการจริงหลังdeployment ไม่ถือว่าCIผ่านแปลว่าคุณภาพmodelทุกสำนวนผ่าน

## อัปเดต 16 ตุลาคม 2026 — Inbox และศูนย์ AI

AI Inbox รวมรูปกับคำอธิบาย รองรับ paste/drop และส่งหลังตรวจตัวอย่าง ใช้ routing ของ workspace โดยไม่เลือก Private/Cloud ต่อครั้ง มีค้นหา/กรองร่าง แยกสถานะงานจาก Chat และส่งรูปเดิมใหม่ได้เมื่ออ่านล้มเหลวและยังไม่มีร่าง การอ่านรูปส่งเฉพาะรูป/คำอธิบายและจำกัดงบคำตอบแยกจาก Chat

แก้ช่อง token ที่ล้างแล้วสลับเป็นค่า0เอง พร้อมปรับ Thinking/Temperature ร่วมกันใน API ที่รองรับ และศูนย์ตั้งค่า AI 5 แท็บ: โมเดลและลำดับ, การเชื่อมต่อ, การใช้งานและงบ, ความจำของฉัน, ห้องทดสอบ มีสถานะตาม routing และบันทึกพร้อมทดสอบแบบผู้ใช้สั่ง ค่าในฟอร์มไม่หายเมื่อสลับแท็บ

ระยะแรกของ UX เสร็จแล้ว; ระยะถัดไปยังต้องย้ายโครงสร้างให้ Connection เดียวใช้ร่วมหลายโมเดล/งานได้ และเก็บผล probe แบบถาวรโดยผูกกับรุ่นการตั้งค่า ไม่ถือว่าการแสดงแท็บการเชื่อมต่อทำงานย้ายฐานข้อมูลเสร็จแล้ว ผลตรวจ local ล่าสุด: backend869เคส และ browser86เคสผ่าน; live provider/เครื่องปลายทางของชุดนี้ยังต้องตรวจหลังส่งมอบ

## อัปเดต 20 ตุลาคม 2026 — นำเข้ารายการและ shared connections

เพิ่มนำเข้า statement แบบ CSV ผ่านหน้า `/imports`: เลือกคอลัมน์ วันที่ บัญชีและหมวด ตรวจซ้ำด้วยรหัสธนาคารหรือ fingerprint ทวนก่อนยืนยันทั้งชุด ใช้ ledger เดิมแบบ atomic/idempotent แยกชุดตัวอย่างตามผู้ใช้และ workspace ไม่เรียก AI รองรับ UTF-8/Windows-874 ไม่รวม PDF/XLSX หรือการเชื่อมธนาคารโดยตรง รายละเอียดใน [Statement import](STATEMENT_IMPORT.md)

หน้าวิเคราะห์มีปุ่มวันนี้ตาม Asia/Bangkok เทียบกับเมื่อวาน ส่วนศูนย์ AI เพิ่ม connection จริงที่แชร์ URL/คีย์ร่วมหลายโมเดลและงานได้ พร้อม migration รักษาค่าของโมเดลเดิมโดยไม่ให้กรอกคีย์ใหม่ งาน shared connections ของระยะสองจึงทำแล้ว ส่วนประวัติ probe ถาวรยังไม่ทำ

ชุดนี้มี migration `connections_and_imports` ต้องสำรองก่อนอัปเดต การส่งมอบในเครื่องพัฒนาแยกจากการ push/CI และ deploy Ubuntu จริง
