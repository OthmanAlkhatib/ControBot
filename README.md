# ControBot

بوت Telegram عربي لإدارة حضور المجلس الشبابي والاعتذارات والغرامات والتجميد. المشروع مبني بـPython و`python-telegram-bot` غير المتزامنة، ويستخدم SQLite دائمة مع WAL ومهاجرات Schema.

> الحالة الحالية موثقة بدقة في [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md). اكتمل التنفيذ والتحقق المحلي، ويبقى التجريب الفعلي مع حسابات Telegram الحقيقية وعلى VPS قبل اعتماد الإنتاج.

## القرارات المعتمدة

- موافقة الأدمن على الطوارئ المتأخرة مفعّلة افتراضياً.
- ميزة الإبلاغ عن التأخر مطفأة افتراضياً، ومهلتها الافتراضية عند التشغيل 10 دقائق.
- سحب الاعتذار فوري ولا يحتاج موافقة، ويصل إشعار للأدمن الرئيسي. إذا سُجّل المعتذر حاضراً دون أن يسحب اعتذاره يصله تنبيه للتواصل وتصحيح السجل.
- الاعتذار من نوع «غير ذلك» يتطلب سبباً حراً، سواء كان مبكراً أو متأخراً غير طارئ. يظهر السبب فوراً في ملف العضو الإداري ما دام الاعتذار فعّالاً، ويُحذف سجل الاعتذار وسببه نهائياً عند سحبه.
- الحضور أونلاين محدود افتراضياً بمرة في شهر تاريخ المجلس، مع حد قابل للتغيير وإعفاء دائم لأعضاء محددين. طلب الرابط يسجل العضو حاضراً أونلاين.
- كل مجلس يملك «محتوى المجلس» النصي. يطلبه البوت عند الإنشاء، ويظهر للعضو في المجلس القادم وسجل الحضور، ويمكن تعديل عنوان المجلس أو تاريخه أو وقته أو محتواه كل حقل على حدة.
- يمكن للأدمن الرئيسي حذف المجلس القادم فقط بعد شاشة تأكيد؛ تُلغى مهامه وتُحذف بياناته التابعة ويصل إشعار إلغاء للأعضاء.
- قبول طارئ متأخر يعفي غرامة التأخر فقط. إذا كان نوع الاعتذار «غير ذلك» يبقى غياباً محتسباً في قاعدة الاستبعاد، لكنه لا يدخل في رصيد الغياب دون اعتذار.
- التقارير تتضمن شاشة «متابعة خطر الاستبعاد» للمستحقين للمراجعة والقريبين من الحد، مرتبة من الأخطر، مع فتح ملف العضو مباشرة ومن دون استبعاد تلقائي.
- المشرف عضو نشط يُختار من قائمة الأعضاء ثم تُضاف له صلاحية الحضور و/أو المالية. يحتفظ بواجهة العضو وإشعاراتها، ويمكن تعديل صلاحياته أو إزالة الإشراف من دون إزالة عضويته.
- إدارة الأعضاء تعرض العدد الفعلي للأعضاء النشطين، وتفصل الأعضاء المزالين في قائمة مستقلة يمكن فتح ملفاتهم التاريخية منها.
- ملف العضو يتيح تعديل اسمه مباشرة مع مزامنة اسم المشرف إن كان العضو مشرفاً، وإشعار العضو بالاسم السابق والجديد.
- اختيار التجميد يتم من قائمة أسماء الأعضاء، ويصل للعضو إشعار بمدة التجميد أو فكه المبكر. العضو لا يقدم اعتذاراً عن مجلس يقع ضمن مدة تجميده لأنه غير مطالب بحضوره.
- عند تثبيت المجلس يصل لكل عضو إشعار بحالته النهائية، ويصله إشعار آخر إذا صححت الإدارة حالته لاحقاً.
- جميع نتائج الإجراءات الإدارية تعرض الإجراء المنفذ والهدف أو القيمة الجديدة بدلاً من رسالة «تم الحفظ» العامة.
- كل إجراء مالي ينفذه مشرف يصل فوراً للأدمن الرئيسي مع الحالة قبل الإجراء وبعده.
- الغرامة المدفوعة ثابتة. المعفاة يمكن إعادة فتحها فتعود إلى قيمتها الأصلية المحفوظة.
- `output.log` يحفظ `WARNING` و`ERROR` و`CRITICAL` فقط. الإجراءات الإدارية الناجحة لا تكتب فيه؛ الوقائع الإدارية المطلوبة للمساءلة تحفظ في جدول `audit_log`.
- التنقل الرئيسي ولوحة الإدارة يستخدمان Reply Keyboard سريعة وقابلة للطي وإعادة الفتح من أيقونة لوحة المفاتيح؛ القرارات والصفحات والتأكيدات تستخدم Inline Keyboard مع زر رجوع سياقي.
- زر «رجوع» داخل البوت ينتقل خطوة واحدة للخلف في النماذج متعددة الخطوات. زر الرجوع الخاص بنظام الهاتف لا يرسل حدثاً للبوت؛ عادةً يخفي لوحة المفاتيح أو يغلق المحادثة وفق سلوك تطبيق Telegram.
- عند إضافة عضو يُرسل له إشعار ترحيبي مع لوحة الاستخدام، ويُستعاد الإشعار غير المنشأ بعد إعادة التشغيل. يلزم أن يكون الحساب قد بدأ محادثة مع البوت كي يسمح Telegram للبوت بمراسلته.
- ينشر البوت عند الإقلاع أوامر `/start` و`/help` و`/cancel` و`/admin` في زر Menu الخاص بTelegram.

## البنية

```text
ControBot/
├── migrations/                      # مخطط SQLite ومهاجرات v1..v8
├── deploy/controbot.service         # خدمة systemd
├── deploy/build-release.ps1         # حزمة كود آمنة للنقل المباشر إلى VPS
├── scripts/check_database.py        # فحص سلامة النسخة
├── scripts/migrate_database.py      # نسخة أمان وترحيل قاعدة بلا تشغيل Telegram
├── src/controbot/
│   ├── backup.py                    # تصدير/استعادة SQLite الآمنة
│   ├── business.py                  # قواعد الأعمال والصلاحيات
│   ├── config.py                    # إعدادات البيئة
│   ├── database.py                  # الاتصال والمهاجرات والمعاملات
│   ├── defaults.py                  # الإعدادات والنصوص العربية الافتراضية
│   ├── logging_config.py            # output.log الدوّار
│   ├── main.py                      # نقطة التشغيل
│   ├── notifications.py             # إرسال مقاوم للفشل ومنع التكرار
│   ├── scheduler.py                 # استعادة المهام بعد إعادة التشغيل
│   ├── telegram_ui.py               # واجهة Telegram العربية
│   └── time_utils.py                # UTC وEurope/Berlin
├── tests/                           # اختبارات قواعد الأعمال والنسخ والـlogging
├── .env.example
├── requirements.txt
├── requirements-dev.txt
└── IMPLEMENTATION_STATUS.md
```

جميع الطوابع الزمنية الدائمة تخزن UTC مع offset. العرض والحدود اليومية والتجميد تستخدم `Europe/Berlin`. مبالغ الغرامات تخزن بالسنتات الصحيحة، وليس floating point.

## تشغيل محلي

يتطلب Python 3.12 أو أحدث.

```bash
python -m venv .venv
source .venv/bin/activate          # Linux/macOS
# على Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
```

عدّل `.env`:

```dotenv
BOT_TOKEN=توكن_البوت
SUPER_ADMIN_TELEGRAM_ID=123456789
DATABASE_PATH=./data/controbot.db
LOG_PATH=./output.log
TIMEZONE=Europe/Berlin
```

ثم:

```bash
PYTHONPATH=src python -m controbot.main
```

على PowerShell استخدم `$env:PYTHONPATH="src"` ثم `python -m controbot.main`.

عند التشغيل الأول تنشأ قاعدة البيانات، تطبق المهاجرات، يثبت الأدمن الرئيسي من `SUPER_ADMIN_TELEGRAM_ID`، وتزرع النصوص والإعدادات الافتراضية.

## قاعدة العرض التجريبية

يوجد مولد آمن في `scripts/seed_demo_database.py`، وقاعدة العرض الأحدث هي `data/controbot-demo-v2.db`. تحتوي على 20 مجلساً وأكثر من 30 عضواً ومئات السجلات، مع روابط دخول وصلاحيات مشرفين وحضور أونلاين وإعفاء دائم واعتذارات وطوارئ وتجميد وتأخر وغرامات وتسويات. الحساب `673152931` مجهز لتجربة واجهة العضو. راجع [DEMO_DATA.md](DEMO_DATA.md).

## الاختبارات والجودة

```bash
pytest -q
ruff check .
python -m compileall -q src
```

الاختبارات الحالية (81 اختباراً) تغطي ما سبق، إضافة إلى اختيار المشرف من الأعضاء واحتفاظه بعضويته وواجهته، صلاحيات المشرفين المستقلة، روابط الدخول واستهلاكها وإعادة التفعيل، فترات العضوية وتصحيح الفترات المكررة مع نسخة احتياطية، تعديل الاسم، التجميد وإشعاراته، إشعار الحالة عند تثبيت المجلس وتصحيحها لاحقاً، الحد الشهري للأونلاين والإعفاء، السبب الحر المبكر والمتأخر، ظهوره الفوري وحذفه بعد السحب، تنظيف بيانات السحب القديمة، دورات الاعتذار والسحب وإعادة الاعتذار، إشعارات التعديل المالي للعضو، الاستثناء الإداري، إعادة فتح الغرامة إلى أصلها، محتوى المجلس والتعديل الانتقائي لحقوله، حذف المجلس القادم بأمان، متابعة خطر الاستبعاد، والتقارير والواجهات الموسعة.

## `output.log`

الملف ينشأ تلقائياً في `LOG_PATH` ويستخدم تدويراً بحجم افتراضي 5 MiB وخمس نسخ. لا يحفظ INFO ولا الإجراءات الإدارية الناجحة. الصيغة:

```text
2026-11-22 23:15:40+0100 | ERROR | telegram_ui.py:608 | وصف الخطأ
```

الحقول: التاريخ والوقت مع المنطقة، مستوى الخطورة، اسم الملف، رقم السطر، والوصف. غيّر الحجم والعدد عبر `LOG_MAX_BYTES` و`LOG_BACKUP_COUNT`.

لقراءته:

```bash
tail -f /var/log/controbot/output.log
grep -E 'WARNING|ERROR|CRITICAL' /var/log/controbot/output.log
```

`audit_log` مختلف: هو سجل أعمال مطلوب لحماية التاريخ الإداري والمالي، وليس log تقنياً. لا ينسخ الإجراءات الناجحة إلى `output.log`.

## بنية VPS الآمنة للتحديثات

لا يوضع الكود والبيانات والأسرار في المجلد نفسه. البنية المعتمدة:

```text
/opt/controbot/releases/<timestamp>/    كود كل إصدار
/opt/controbot/current                  رابط إلى الإصدار العامل
/opt/controbot/venv/                    بيئة Python المشتركة
/var/lib/controbot/controbot.db         البيانات الفعلية الدائمة
/var/backups/controbot/                 نسخ ما قبل التحديث
/var/log/controbot/output.log           الأخطاء والتحذيرات
/etc/controbot/controbot.env            التوكن والإعدادات السرية
```

بهذا لا يحتوي ملف الإصدار على قاعدة أو توكن، ولا تستطيع عملية استبدال الكود مسح بيانات الإنتاج.

## أول نشر على Ubuntu/Debian VPS

على الخادم:

```bash
sudo apt update
sudo apt install -y python3 python3-venv sqlite3 openssh-server
sudo useradd --system --home /opt/controbot --shell /usr/sbin/nologin controbot
sudo mkdir -p /opt/controbot/releases /var/lib/controbot /var/backups/controbot /var/log/controbot /etc/controbot
sudo chown -R controbot:controbot /opt/controbot /var/lib/controbot /var/backups/controbot /var/log/controbot
sudo chown root:controbot /etc/controbot
sudo chmod 750 /etc/controbot
```

أنشئ `/etc/controbot/controbot.env`:

```dotenv
BOT_TOKEN=التوكن_الحقيقي
SUPER_ADMIN_TELEGRAM_ID=رقمك
DATABASE_PATH=/var/lib/controbot/controbot.db
LOG_PATH=/var/log/controbot/output.log
TIMEZONE=Europe/Berlin
LOG_MAX_BYTES=5242880
LOG_BACKUP_COUNT=5
```

ثم:

```bash
sudo chown root:controbot /etc/controbot/controbot.env
sudo chmod 640 /etc/controbot/controbot.env
```

على اللابتوب، من PowerShell داخل المشروع، شغّل الاختبارات ثم ابنِ حزمة لا تحتوي `.env` أو `data/` أو السجلات:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
powershell -ExecutionPolicy Bypass -File .\deploy\build-release.ps1
scp .\dist\controbot-YYYYMMDD-HHMMSS.tar.gz USER@VPS_IP:/tmp/controbot-release.tar.gz
```

على الخادم:

```bash
STAMP=$(date +%Y%m%d-%H%M%S)
RELEASE=/opt/controbot/releases/$STAMP
sudo mkdir -p "$RELEASE"
sudo tar -xzf /tmp/controbot-release.tar.gz -C "$RELEASE"
sudo chown -R root:controbot "$RELEASE"
sudo chmod -R o-rwx "$RELEASE"
sudo -u controbot python3 -m venv /opt/controbot/venv
sudo -u controbot /opt/controbot/venv/bin/pip install --upgrade pip
sudo -u controbot /opt/controbot/venv/bin/pip install -r "$RELEASE/requirements.txt"
sudo -u controbot env PYTHONPATH="$RELEASE/src" /opt/controbot/venv/bin/python "$RELEASE/scripts/migrate_database.py" --database /var/lib/controbot/controbot.db
sudo ln -sfn "$RELEASE" /opt/controbot/current
sudo cp "$RELEASE/deploy/controbot.service" /etc/systemd/system/controbot.service
sudo systemctl daemon-reload
sudo systemctl enable --now controbot
sudo systemctl status controbot --no-pager
```

راقب الإقلاع الأول:

```bash
sudo journalctl -u controbot -n 100 --no-pager
sudo -u controbot /opt/controbot/venv/bin/python /opt/controbot/current/scripts/check_database.py /var/lib/controbot/controbot.db
```

## كل تحديث لاحق من اللابتوب

1. اختبر محلياً وابنِ الحزمة وشغّل `scp` كما في الأعلى. النقل مباشر ومشفّر عبر SSH ولا يمر على GitHub أو أي مستودع عام.
2. على الخادم فك الحزمة في مجلد إصدار جديد وثبّت المتطلبات قبل إيقاف البوت.
3. أوقف البوت، خذ نسخة SQLite متسقة، طبّق المهاجرات على نفس قاعدة الإنتاج، بدّل رابط `current`، ثم شغّله:

```bash
STAMP=$(date +%Y%m%d-%H%M%S)
RELEASE=/opt/controbot/releases/$STAMP
sudo mkdir -p "$RELEASE"
sudo tar -xzf /tmp/controbot-release.tar.gz -C "$RELEASE"
sudo chown -R root:controbot "$RELEASE"
sudo chmod -R o-rwx "$RELEASE"
sudo -u controbot /opt/controbot/venv/bin/pip install -r "$RELEASE/requirements.txt"

sudo systemctl stop controbot
sudo -u controbot env PYTHONPATH="$RELEASE/src" /opt/controbot/venv/bin/python "$RELEASE/scripts/migrate_database.py" --database /var/lib/controbot/controbot.db --backup "/var/backups/controbot/pre-$STAMP.db"
sudo ln -sfn "$RELEASE" /opt/controbot/current
sudo cp "$RELEASE/deploy/controbot.service" /etc/systemd/system/controbot.service
sudo systemctl daemon-reload
sudo systemctl start controbot
sudo systemctl is-active controbot
sudo journalctl -u controbot -n 80 --no-pager
```

المهاجرات تعدل بنية الجداول في مكانها وتحافظ على الصفوف الفعلية. لا تنسخ `controbot.db` من اللابتوب فوق قاعدة الخادم أبداً. إذا احتجت نسخة إنتاج خاصة على اللابتوب للاحتفاظ الآمن، صدّرها من البوت أو انقل نسخة `/var/backups/controbot` عبر `scp` واحفظها في مكان مشفر، ولا تدخلها في حزمة الإصدار.

للرجوع عند فشل تحديث: أوقف الخدمة، أعد رابط `current` إلى مجلد الإصدار السابق، واستعد نسخة `pre-<timestamp>.db` ثم شغّل الخدمة وافحص السجل. لا تحذف الإصدار السابق أو نسخة ما قبل التحديث حتى ينجح التجريب الفعلي.

## نقل البوت إلى VPS جديد

1. من البوت القديم: الأدمن الرئيسي ← النسخ الاحتياطي ← تصدير.
2. ثبّت المشروع والمتطلبات و`.env` على الخادم الجديد. الأسرار لا تكون داخل SQLite.
3. شغّل البوت الجديد بقاعدة فارغة، ثم أرسل النسخة عبر مسار الاستعادة وأكد التحذير.
4. بعد نجاح الفحص والاستعادة، أوقف الخادم القديم لتجنب تشغيل نسختين بالتوكن نفسه.

الاستعادة تتحقق من SQLite ونسخة المخطط، تنشئ نسخة إنقاذ للحالة الحالية، تستبدل البيانات، ثم تعيد الاتصال والمهاجرات. عند الفشل تحاول الرجوع إلى نسخة الإنقاذ.

## ملاحظات أمنية وتشغيلية

- لا تضع `.env` أو قاعدة البيانات أو النسخ الاحتياطية في Git.
- النسخة الاحتياطية تحوي بيانات شخصية؛ لا يرسلها البوت إلا للأدمن الرئيسي.
- Telegram User ID هو الهوية؛ لا تعتمد الصلاحية على username أو إخفاء الزر.
- حظر العضو للبوت لا يحذفه ولا يجمّده. تفشل رسالته وحدها ويستمر إرسال الدفعة.
- لا توجد نسخ احتياطية دورية، أو دفع جزئي، أو حذف تلقائي بسبب حدود الغياب. التسجيل متاح فقط عبر رابط دخول يولده الأدمن.

