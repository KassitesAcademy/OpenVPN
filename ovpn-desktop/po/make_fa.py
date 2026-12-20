"""Generate po/fa.po from the .pot template and the table below."""
import re, sys

T = {
"Cannot import this file": "وارد کردن این فایل ممکن نیست",
"Import failed": "وارد کردن ناموفق بود",
"Line %d: “%s” is not allowed in a profile.": "خط %d: «%s» در پروفایل مجاز نیست.",
"Delete “%s”?": "«%s» حذف شود؟",
"The profile and its saved password will be removed.": "پروفایل و گذرواژه‌ی ذخیره‌شده‌ی آن حذف خواهند شد.",
"Delete": "حذف",
"Saved password removed": "گذرواژه‌ی ذخیره‌شده حذف شد",
"This profile cannot be used": "این پروفایل قابل استفاده نیست",
"Connected": "متصل",
"Connection lost": "اتصال قطع شد",
"Reconnecting to %s…": "در حال اتصال دوباره به %s…",
"Connection failed": "اتصال ناموفق بود",
"Authentication failed": "احراز هویت ناموفق بود",
"OK": "تأیید",
"Sign-in required": "ورود لازم است",
"Complete the sign-in in your browser.": "ورود را در مرورگر خود کامل کنید.",
"Disconnected": "قطع",
"Waiting for authorisation…": "در انتظار تأیید دسترسی…",
"Connecting…": "در حال اتصال…",
"Connection lost, reconnecting…": "اتصال قطع شد، در حال اتصال دوباره…",
"Disconnecting…": "در حال قطع اتصال…",
"Resolving server name": "یافتن آدرس سرور",
"Opening connection": "باز کردن ارتباط",
"Contacting server": "تماس با سرور",
"Authenticating": "احراز هویت",
"Receiving settings": "دریافت تنظیمات",
"Setting up the tunnel": "ساخت تونل",
"Adding routes": "افزودن مسیرها",
"Waiting for sign-in": "در انتظار ورود",
"Starting": "در حال شروع",
"Add profile (.ovpn)": "افزودن پروفایل (.ovpn)",
"Preferences": "تنظیمات",
"About": "درباره",
"Quit": "خروج",
"No VPN profiles yet": "هنوز پروفایلی وجود ندارد",
"Import the .ovpn file from your VPN provider or administrator.\nYou can also drop the file onto this window.":
    "فایل ‎.ovpn را که از ارائه‌دهنده‌ی VPN یا مدیر شبکه گرفته‌اید وارد کنید.\nمی‌توانید فایل را روی همین پنجره بکشید و رها کنید.",
"Import profile…": "وارد کردن پروفایل…",
"Activity": "فعالیت",
"Log": "گزارش",
"Profile": "پروفایل",
"Connected for": "مدت اتصال",
"Downloaded": "دریافت‌شده",
"Uploaded": "ارسال‌شده",
"Your VPN address": "آدرس شما در VPN",
"Copy": "رونوشت",
"Save…": "ذخیره…",
"Rename…": "تغییر نام…",
"Edit configuration…": "ویرایش پیکربندی…",
"Forget saved password": "فراموش کردن گذرواژه‌ی ذخیره‌شده",
"Delete profile": "حذف پروفایل",
"Connect": "اتصال",
"Disconnect": "قطع اتصال",
"Save log": "ذخیره‌ی گزارش",
"Save": "ذخیره",
"Cancel": "انصراف",
"Name": "نام",
"Server": "سرور",
"… and %d more": "… و %d مورد دیگر",
"Device": "دستگاه",
"Sign-in": "ورود",
"Username and password": "نام کاربری و گذرواژه",
"Runs commands": "اجرای دستور",
"Yes, approved": "بله، تأیید شده",
"Yes, not approved yet": "بله، هنوز تأیید نشده",
"Stored in": "محل ذخیره",
"Choose an OpenVPN profile": "یک پروفایل OpenVPN انتخاب کنید",
"Import": "وارد کردن",
"OpenVPN profiles": "پروفایل‌های OpenVPN",
"All files": "همه‌ی فایل‌ها",
"Rename profile": "تغییر نام پروفایل",
"New name": "نام جدید",
"Download": "دریافت",
"Upload": "ارسال",
"Reconnecting…": "در حال اتصال دوباره…",
"Not connected": "متصل نیست",
"Open window": "باز کردن پنجره",
"Show or hide": "نمایش یا پنهان کردن",
"Private key password": "گذرواژه‌ی کلید خصوصی",
"Sign in to the VPN": "ورود به VPN",
"%s credentials": "اطلاعات ورود %s",
"The server rejected the credentials. Please try again.": "سرور اطلاعات ورود را نپذیرفت. دوباره تلاش کنید.",
"Username": "نام کاربری",
"Password": "گذرواژه",
"Remember in the system keyring": "ذخیره در حلقه‌کلید سیستم",
"One-time codes cannot be remembered": "کدهای یک‌بارمصرف قابل ذخیره نیستند",
"runs a program as administrator": "برنامه‌ای را با دسترسی مدیر اجرا می‌کند",
"loads native code as administrator": "کد بومی را با دسترسی مدیر بارگذاری می‌کند",
"allows scripts to run": "اجازه‌ی اجرای اسکریپت می‌دهد",
"conflicts with the management channel used by this app": "با کانال مدیریتی مورد استفاده‌ی این برنامه تداخل دارد",
"changes how the process runs": "نحوه‌ی اجرای فرایند را تغییر می‌دهد",
"writes its own log file": "فایل گزارش جداگانه می‌نویسد",
"writes files as administrator": "با دسترسی مدیر فایل می‌نویسد",
"changes the working directory": "پوشه‌ی کاری را تغییر می‌دهد",
"includes another file": "فایل دیگری را شامل می‌شود",
"Import profile": "وارد کردن پروفایل",
"Files referenced by the profile were not found next to it and were not imported:":
    "فایل‌هایی که پروفایل به آن‌ها اشاره می‌کند کنار آن پیدا نشدند و وارد نشدند:",
"Some referenced files are too large and were skipped.": "برخی فایل‌های مرجع بیش از حد بزرگ بودند و رد شدند.",
"These options were switched off because this app manages them itself:": "این گزینه‌ها غیرفعال شدند چون خود برنامه آن‌ها را مدیریت می‌کند:",
"This profile runs commands with administrator rights": "این پروفایل دستورهایی را با دسترسی مدیر اجرا می‌کند",
"Only continue if you got it from someone you trust, such as your employer or VPN provider. A malicious profile can take over this computer.":
    "فقط اگر آن را از منبع مورد اعتماد (مثل سازمان یا ارائه‌دهنده‌ی VPN) گرفته‌اید ادامه دهید. یک پروفایل مخرب می‌تواند کنترل این رایانه را در دست بگیرد.",
"I trust this profile and allow it to run these commands": "به این پروفایل اعتماد دارم و اجرای این دستورها را مجاز می‌کنم",
"Approve commands?": "دستورها تأیید شوند؟",
"Allow and connect": "مجاز کردن و اتصال",
"This profile has changed or has not been approved yet. It wants to run the following with administrator rights:":
    "این پروفایل تغییر کرده یا هنوز تأیید نشده است. می‌خواهد موارد زیر را با دسترسی مدیر اجرا کند:",
"Edit configuration": "ویرایش پیکربندی",
"Close": "بستن",
"Start when I log in": "اجرا هنگام ورود به سیستم",
"Start minimised to the tray": "شروع به‌صورت کوچک‌شده در سینی سیستم",
"Keep running in the tray when the window is closed": "با بستن پنجره، در سینی سیستم فعال بماند",
"Desktop notifications": "اعلان‌های دسکتاپ",
"Automatic": "خودکار",
"Always use systemd-resolved": "همیشه از systemd-resolved استفاده شود",
"Leave DNS alone": "به DNS دست نزن",
"DNS handling": "مدیریت DNS",
"None": "هیچ‌کدام",
"Connect automatically on start": "اتصال خودکار هنگام شروع",
"Saved passwords are kept in your system keyring.": "گذرواژه‌های ذخیره‌شده در حلقه‌کلید سیستم نگهداری می‌شوند.",
"No keyring available: passwords cannot be saved.": "حلقه‌کلید در دسترس نیست؛ گذرواژه‌ها ذخیره نمی‌شوند.",
"A graphical client for OpenVPN on Debian and Ubuntu.\nTalks to OpenVPN through its management interface.":
    "کلاینت گرافیکی OpenVPN برای دبیان و اوبونتو.\nاز طریق رابط مدیریتی خود OpenVPN با آن ارتباط برقرار می‌کند.",
"OpenVPN documentation": "مستندات OpenVPN",
"No such profile: %s\n": "چنین پروفایلی وجود ندارد: %s\n",
}

def unq(block):
    return "".join(bytes(m, "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
                   for m in re.findall(r'"((?:[^"\\]|\\.)*)"', block))

pot = open("po/ovpn-desktop.pot", encoding="utf-8").read()
entries = re.findall(r'((?:#[^\n]*\n)*)msgid ((?:"(?:[^"\\]|\\.)*"\n?)+)msgstr ""', pot)
out = ['# Persian translation for OVPN Desktop.', 'msgid ""', 'msgstr ""',
       '"Project-Id-Version: ovpn-desktop 1.0.0\\n"', '"Language: fa\\n"', '"PO-Revision-Date: 2026-12-20 12:00+0000\\n"', '"Last-Translator: OVPN Desktop\\n"', '"Language-Team: Persian\\n"',
       '"MIME-Version: 1.0\\n"', '"Content-Type: text/plain; charset=UTF-8\\n"',
       '"Content-Transfer-Encoding: 8bit\\n"', '"Plural-Forms: nplurals=2; plural=(n > 1);\\n"', '']
missing = []
def esc(s): return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
for comments, raw in entries:
    mid = unq(raw)
    if not mid:
        continue
    fa = T.get(mid)
    if fa is None:
        missing.append(mid); continue
    flag = "#, python-format\n" if "%" in mid else ""
    out += [flag + f'msgid "{esc(mid)}"', f'msgstr "{esc(fa)}"', ""]
open("po/fa.po", "w", encoding="utf-8").write("\n".join(out))
print("entries:", len(entries) - 1, "translated:", len(entries) - 1 - len(missing), "missing:", missing)
