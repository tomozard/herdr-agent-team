# Herdr Agent Team (`ht`)

ระบบประสานงานทีม Agent สำหรับ **Herdr TUI (`herdr` 0.9+)** และ **Herdr Desktop App (`herdr-app` + `hc`)** พร้อมระบบเลือก Runtime/Model, Model Locks, Guard ความปลอดภัยสำหรับ Git/PR/MR, Knowledge Vault และ Decision Model

## ฟีเจอร์หลัก
1. **รองรับทั้ง Herdr TUI Plugin และ Herdr Desktop App**
   - ใช้งานผ่าน Plugin Actions/Panes ใน `herdr` หรือสั่งตรงจากเทอร์มินัลด้วย `ht`
2. **เลือก Runtime & Model ได้เองทุกบทบาท**
   - รองรับ `agy`, `pi`, `claude`, `opencode`, `codex`, `freehand` (ผ่าน `freehand-go` สำหรับ OpenCode Go)
   - เลือกตอนเปิด (`ht --pick`), ระบุผ่าน flag (`--runtime`, `--manager-runtime`), หรือตั้งค่าถาวร (`ht config`)
3. **ล็อกบทบาทและบล็อกโมเดล/Provider (`ht lock`)**
   - บล็อกโมเดลหรือ provider (`--block-model`, `--block-provider`)
   - ล็อกบทบาทให้อยู่กับ runtime/model ที่กำหนด (`--lock-role`)
4. **Read-Only Git / PR / MR Guards (`guard-bin`)**
   - อนุญาตให้บทบาท `orchestrator` / `pm` รันคำสั่งอ่านอย่างเดียวได้ครบ (`git status`, `git diff`, `git log`, `git show`, `git branch`, `git merge-base`, `git rev-list`, `git ls-remote`, safe `git fetch`, `gh pr list|view|checks|status`, `glab mr list|view`) โดยบล็อก `commit` / `push` / `merge` / `checkout`
5. **จัดการ Workspace Root & ลงทะเบียนโปรเจกต์ (`ht projects` / `ht register`)**
   - ตั้ง `workspace_root` และ `registry_path` ได้ใน `ht config` (`w`) — ค่าเริ่มต้นของ registry, cwd และ vault จะอิงตาม `workspace_root`
   - ลงทะเบียนโปรเจกต์ใหม่เข้า `workspace-registry.yaml` ได้ทันทีด้วย `ht register <path>`, `ht projects add|remove`, หรือสแกนหา git repo อัตโนมัติด้วย `ht projects scan` (และจัดการผ่านเมนู `[p]` ใน `ht config`)
6. **Knowledge Vault & OKF Activity Log (`ht vault`)**
   - เก็บและกำหนด path ของ Vault (`vault_path`, ค่าเริ่มต้น `<workspace_root>/vault`) และ Activity Log (`log.md`) ใน `ht config` (`v`) หรือ `ht vault init`
   - **PM อ่านและค้นหา Vault ได้เอง:** PM รู้ตำแหน่งและโครงสร้าง Vault ตั้งแต่ออกสตาร์ต และค้นหาข้อมูลด้วย `ht vault list` / `ht vault search "<คำค้น>"` หรืออ่านโน้ตตรงๆ ได้ทันที (หรือมอบหมาย `investigator` ด้วย `--knowledge-source vault --vault-read-scope <subpath>` สำหรับการสืบค้นเชิงลึก)
   - **บันทึกแบบจำกัดขอบเขต (`documenter`):** เรียกผ่าน `hteam-spawn documenter ... --knowledge-source vault --vault-write-scope <note-or-log.md>` เพื่อบันทึกโน้ตหรืออัปเดต `log.md` (OKF `# Update Log` ไม่มี frontmatter; โน้ตใหม่มี YAML frontmatter `type:`)
7. **5 โหมดงานตามลักษณะโปรเจกต์ (`explore` / `quick` / `fix` / `implement` / `auto`)**
   - `explore`: สำรวจและเช็กสถานะอย่างเดียว (`investigator`, `researcher`, `sa` — ห้ามแก้โค้ด)
   - `quick`: ปรับเล็กน้อยโดยตรง เช่น เปลี่ยนสี/แก้ข้อความ (`coder`, `refactor`, `documenter` — ไม่ต้องผ่าน `reviewer` หรือ `tester`)
   - `fix` *(ค่าเริ่มต้นสำรอง)*: แก้บั๊ก + ให้ `reviewer` ตรวจ diff อีกชั้น (ยังไม่รัน `tester` เต็มลูป)
   - `implement`: พัฒนาเต็มลูปครบทีม (`sa`, `coder`, `reviewer`, `tester`, `documenter`, ...)
   - `auto`: ใช้ Decision Model (`opencode-go`, `opencode`, `openai`, `gemini`, `jev`, `subq` `subq-snap-1.3`) ช่วยตัดสินโหมดให้อัตโนมัติตามคำสั่งงาน (ตั้งค่าใน `ht config` → `d`)
8. **Parallelism แบบพอดีงาน (Right-Sized) + Pipeline ไม่รอเก้อ + Git Worktree**
   - PM ประเมินก่อนเสมอว่า **ใช้ `coder` 1 ตัวพอหรือไม่** — ถ้าพอก็ใช้แค่ 1 ตัวเพื่อไม่แตก agent เกินจำเป็น; ถ้างานแยกเป็นส่วนอิสระที่ทำขนานแล้วเร็วขึ้นจริง **PM สั่งเปิดทำแบบขนาน/Swarm ได้ทันทีโดยไม่ต้องหยุดรอคำตอบ** (แยก `--instance` + `--work-branch ... --worktree` และแบ่ง File Ownership ไม่ให้ทับกัน พร้อมสรุปแจ้ง Human ทางแชทควบคู่ไปด้วย)
   - **ทำงานแบบ Pipeline ต่อเนื่อง:** พอ Feature A เสร็จ PM สั่ง **`reviewer` + `tester` ตรวจขนานพร้อมกันทันที** (ไม่รอ Feature B) และเมื่อผ่านแล้วส่ง **`documenter` บันทึกลง Vault แบบ async** ระหว่างที่งานอื่นเดินต่อ (จำกัดให้มี `documenter` เขียน `log.md` ทีละ 1 ตัว)
   - หลัง `reviewer`/`tester` ตรวจผ่านและ merge รวมงานแล้ว ปิด worktree ได้ทันทีผ่าน `ht worktree cleanup` (และ `ht stop` จะช่วยเก็บกวาด worktree ที่สะอาด/merge แล้วให้อัตโนมัติโดยไม่ลบงานที่ยังมีไฟล์ค้างหรือยังไม่ merge)

## การติดตั้งและการใช้งาน

### 1. ติดตั้งเป็น Herdr TUI Plugin (สำหรับทุกเครื่อง — macOS / Linux)
ต้องมี `herdr` (0.9.0+), `python3`, และ CLI agent อย่างน้อย 1 ตัว (`claude`, `pi`, `agy`, `opencode`, `codex`, หรือ `freehand` — บทบาทที่ไม่ได้ติดตั้ง CLI ไว้จะ fallback ไปใช้ CLI ที่เครื่องมีให้อัตโนมัติ)
```bash
herdr plugin install tomozard/herdr-agent-team -y
```
คำสั่งนี้จะติดตั้งปลั๊กอินและอัปเดต symlink `~/.local/bin/ht` ให้ชี้ไปยังปลั๊กอินเวอร์ชันล่าสุดโดยอัตโนมัติ จากนั้นเปิด `herdr` แล้วเรียก Action **`Start Agent Team`**, **`Configure Agent Team`**, หรือ **`Stop Agent Team`** (หรือรัน `herdr plugin action invoke --plugin herdr.agent-team start-team`)

*(หากเคยติดตั้งแบบ manual symlink ไปยัง repo เก่าไว้ที่อื่น เช่น `which ht` ไม่ตรงกับ `~/.local/bin/ht` หรือยังไม่เห็นตัวเลือกใหม่ ให้รัน `herdr plugin install tomozard/herdr-agent-team -y` อีกครั้งแล้วตรวจด้วย `ht check`)*

*(หากเครื่องใหม่ยังไม่มีไฟล์ `workspace-registry.yaml` หรือ `vault` สามารถสั่ง `ht config` → `w`/`p`/`v` หรือรัน `ht vault init` และ `ht projects scan` จากใน plugin / terminal ได้เลย)*

### 1.1 ใช้งานบน Rex (Superlogical) — คำสั่ง `rteam`
ทีมเดียวกันรันบน [Rex](https://www.superlogical.com/rex) ได้ผ่าน transport `rex` (session = space, window = tab, block = pane, `$REX_BLOCK` = controller id)
```bash
# ทำครั้งเดียว
ln -s "$PWD/bin/rteam" ~/.local/bin/rteam
# ในหน้าต่าง Rex:
rteam start        # เปิด Orchestrator ใน session "Herdr Team"
rteam open <slug>  # เปิด PM ของโปรเจกต์ (ปกติ Orchestrator เรียกให้เอง)
rteam stop         # ปิดทีม
rteam check        # ตรวจสถานะ (มีบรรทัด rex)
```
ต้องมีคำสั่ง `rex` ใน PATH (หรือตั้ง `REX_BIN`) การตรวจ transport อัตโนมัติจะเลือก `rex` เมื่อมี `$REX_BLOCK` และไม่มีตัวแปรของ Herdr หรือบังคับด้วย `--transport rex` / `HERDR_TEAM_TRANSPORT=rex`

### 2. ใช้งานผ่านคำสั่ง `ht` บน CLI
```bash
# สร้าง symlink ~/.local/bin/ht (ทำครั้งเดียว)
./bin/ht install

# จัดการ OKF Vault, ดึงความทรงจำ, และจัดเก็บ Log รายเดือน
ht vault init
ht vault status
ht vault list
ht vault search "auth"
ht vault recall <project-slug>
ht vault lint
ht vault archive          # preview แผนแยก log เก่าลง logs/archive/YYYY-MM.md
ht vault archive --apply  # ย้ายจริงโดยเก็บข้อมูลครบและเรียง OKF newest-first

# สรุปงานค้างและสถานะ Vault ล่าสุด (Orchestrator ใช้ชุดนี้ทักทายเชิงรุกตอนเปิด `ht`)
ht digest

# ลงทะเบียนโปรเจกต์เข้า workspace-registry.yaml หรือสแกนจาก workspace_root
ht projects scan
ht register /path/to/my-project --name my-project
ht projects list

# เช็กความพร้อมของ Herdr, Vault, CLI และโมเดลบนเครื่อง
ht check

# เปิดทีมพร้อมเมนูเลือก Runtime ของ Orchestrator และ Manager
ht --pick

# หรือระบุตรงๆ
ht --runtime agy --manager-runtime claude --vault-path ~/Workspaces/vault

# ตั้งค่าถาวร (Role, Decision Model, Locks, Default Mode, Vault)
ht config

# ล็อก/บล็อกโมเดล
ht lock --block-model "claude-opus-*" --block-provider antigravity
ht lock --lock-role pm claude --model sonnet

# เลือก transport แบบระบุตรงๆ (auto | app | tui)
ht --transport tui
ht stop --transport tui
```

## Freehand + OpenCode Go

OpenCode Go ต้องได้รับ header `x-opencode-session` ทุก request แต่ Freehand ไม่รองรับ custom header จึงมีตัวช่วยในปลั๊กอิน:

- `bin/freehand-go-proxy` — proxy เล็ก ๆ บน `127.0.0.1` ที่เติม header ให้ก่อนส่งต่อไป OpenCode Go (ไม่เก็บ API key; ส่ง `Authorization` ของ Freehand ต่อ) ใช้ `--derive-session` เพื่อแยก session ตามบทสนทนาเมื่อรัน proxy ตัวเดียวร่วมกันหลาย session
- `bin/freehand-go` — wrapper เปิด proxy ชั่วคราวแล้วรัน Freehand ผ่าน OpenCode Go

หรือจะรัน proxy ค้างไว้ (เช่นผ่าน launchd) แล้วตั้ง `api_base` ใน `~/.freehand/config.json` ชี้ไปที่ proxy ก็ทำให้ `freehand` ธรรมดาใช้ OpenCode Go ได้โดยไม่ต้องผ่าน wrapper

```bash
# เก็บ API key ครั้งเดียว (อ่านจาก OPENCODE_API_KEY หรือ auth ของ OpenCode)
freehand login --key-env OPENCODE_API_KEY

# ใช้ Freehand กับ OpenCode Go (ค่าเริ่มต้น deepseek-v4-pro)
freehand-go                      # interactive
freehand-go -p "fix the test"     # headless
FREEHAND_GO_MODEL=kimi-k3.1-pro freehand-go
```

ในทีม Agent Team: `hteam-spawn ... --runtime freehand --model opencode-go/<model>` (หรือ `ht config` → เลือก runtime `freehand`)

> **การทำงานในทีม:**
> - worker roles รันแบบ headless one-shot (`-p`) แล้วรายงานกลับ controller ผ่าน `hc send`
> - `orchestrator`/`pm` ใช้ `bin/freehand-resident` ซึ่งคง Freehand session ไว้และรับข้อความต่อเนื่องทาง stdin (ผ่าน `hc send`) ทีละ turn

## การป้องกันการค้าง (Timeout & Recursion Guard)
- ทุกคำสั่ง `git` / `gh` / `glab` ที่รันผ่าน `guard-bin` จะตรวจซ้ำไม่ให้วนเรียกตัวเอง (`HERDR_GUARD_DEPTH` สูงสุด 3 ชั้น -> exit `126`) และจำกัดเวลาทำงานอัตโนมัติผ่าน `ht-timeout`
- ค่าเริ่มต้นของ timeout คือ `60` วินาที สามารถปรับหรือปิดได้ผ่าน `HERDR_GUARD_TIMEOUT` (เช่น `HERDR_GUARD_TIMEOUT=120` หรือ `HERDR_GUARD_TIMEOUT=0` เพื่อปิด)
- บน macOS/Linux ที่ไม่มีคำสั่ง GNU `timeout` สามารถเรียกใช้ `ht-timeout <seconds> <command> [args...]` โดยตรงได้ (ส่งคืน exit code `124` เมื่อหมดเวลา)

## การเผยแพร่บน Herdr Plugin Marketplace (`https://herdr.dev/tui/plugins/`)
1. เก็บ [`herdr-plugin.toml`](./herdr-plugin.toml) ไว้ที่ root ของ public GitHub repository บน branch หลัก (`main`)
2. เพิ่ม GitHub repository topic ชื่อ **`herdr-plugin`** เพื่อให้ Herdr Marketplace ดึงรายการและแสดงปลั๊กอินอัตโนมัติ
3. Config และ State ของปลั๊กอินจัดเก็บผ่าน `HERDR_PLUGIN_CONFIG_DIR` / `HERDR_PLUGIN_STATE_DIR` จึงไม่สูญหายเมื่ออัปเดตปลั๊กอิน
