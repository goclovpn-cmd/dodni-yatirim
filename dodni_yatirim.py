import sys
import os
import json
import uuid
import ssl
import base64
import shutil
import zipfile
import traceback
import urllib.request
import urllib.error
from datetime import datetime, timezone
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QComboBox, QDoubleSpinBox, QCheckBox, QTabWidget, QFrame,
    QMessageBox, QDialog, QFormLayout, QLineEdit, QAbstractItemView,
    QFileDialog, QGroupBox, QTextEdit, QListWidget, QListWidgetItem,
    QInputDialog, QDateEdit
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QUrl, QDate, QTimer
from PyQt5.QtGui import QColor, QFont, QDesktopServices, QTextCharFormat

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    import certifi
except ImportError:
    certifi = None

APP_TITLE = "DODNI // Yatırım — Banka Döviz ve Kıymetli Madenler (v1.2)"

SUPABASE_URL = "https://ezjxkyebokmapdlctsyc.supabase.co"
SUPABASE_ANON_KEY = "sb_publishable_YzRMnKypeh5_NwJHWztyvQ_t-BCs6fe"
SUPABASE_TABLE = "yatirim_portfoyleri"

YASAL_UYARI = (
    "Yasal Uyarı: Bu uygulama yalnızca kişisel takip amacıyla geliştirilmiştir; bankalar veya Yahoo Finance ile "
    "resmi bağlantısı yoktur. Spot kurlar gecikmeli/hatalı olabilir. Banka alış/satış kurları, sabitlenmedikçe "
    "makas ayarına göre hesaplanan TAHMİNİ değerlerdir. Yatırım tavsiyesi değildir."
)


def _uygulama_dizini():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _veri_dizini_bul():
    """Veriler kalıcı kullanıcı klasöründe (%APPDATA%\\DODNI_Yatirim\\data) tutulur."""
    taban = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(taban, "DODNI_Yatirim", "data")


DATA_DIR = _veri_dizini_bul()
DATA_FILE = os.path.join(DATA_DIR, "yatirim_data.json")
SESSION_FILE = os.path.join(DATA_DIR, "sb_session.json")
ALARM_DURUM_FILE = os.path.join(DATA_DIR, "alarm_durum.json")
LOG_FILE = os.path.join(DATA_DIR, "hata_log.log")


def eski_veriyi_tasi():
    """v1.0 ve öncesinde veriler program klasörüne (kurulu sürümde _internal\\data) yazılıyordu."""
    if os.path.exists(DATA_FILE):
        return
    adaylar = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"),
        os.path.join(_uygulama_dizini(), "data"),
        os.path.join(_uygulama_dizini(), "_internal", "data"),
    ]
    for eski in adaylar:
        if os.path.abspath(eski) == os.path.abspath(DATA_DIR):
            continue
        if os.path.exists(os.path.join(eski, "yatirim_data.json")):
            os.makedirs(DATA_DIR, exist_ok=True)
            for ad in ("yatirim_data.json", "sb_session.json"):
                kaynak = os.path.join(eski, ad)
                if os.path.exists(kaynak):
                    shutil.copy2(kaynak, os.path.join(DATA_DIR, ad))
            return


def hata_yakalayici_kur():
    """Slotlardaki yakalanmamış hatalar PyQt5'te uygulamayı kapatır; bunun yerine kaydet ve göster."""
    def yakala(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        metin = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now().strftime('%d.%m.%Y %H:%M:%S')} =====\n{metin}")
        except Exception:
            pass
        try:
            app = QApplication.instance()
            if app is not None and QThread.currentThread() == app.thread():
                QMessageBox.critical(
                    None, "Beklenmeyen Hata",
                    "İşlem sırasında beklenmeyen bir hata oluştu. Kayıtlı verileriniz korunmuştur.\n\n"
                    f"{exc_type.__name__}: {exc}\n\nAyrıntılar: {LOG_FILE}"
                )
        except Exception:
            pass
    sys.excepthook = yakala


def _dpapi(veri, sifrele):
    """Windows DPAPI ile veriyi mevcut Windows kullanıcısına bağlı olarak şifreler / çözer."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    tampon = ctypes.create_string_buffer(veri, len(veri))
    giris = BLOB(len(veri), ctypes.cast(tampon, ctypes.POINTER(ctypes.c_char)))
    cikis = BLOB()
    crypt32 = ctypes.windll.crypt32
    fonk = crypt32.CryptProtectData if sifrele else crypt32.CryptUnprotectData
    if not fonk(ctypes.byref(giris), None, None, None, None, 0x01, ctypes.byref(cikis)):
        raise OSError("DPAPI işlemi başarısız.")
    try:
        return ctypes.string_at(cikis.pbData, cikis.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(cikis.pbData, ctypes.c_void_p))


# Bulut karşılaştırmasında ve indirmede cihaza özgü kabul edilen alanlar
CIHAZA_OZEL_ALANLAR = ("spot_kurlar", "son_guncelleme", "son_bulut_esitleme", "otomatik_esitle", "tema")


def veri_imzasi(veri):
    """Kur, zaman damgası gibi değişken alanlardan arındırılmış, sıradan bağımsız içerik özeti."""
    if not isinstance(veri, dict):
        return None

    def f(v):
        try:
            return round(float(v), 6)
        except Exception:
            return 0.0

    islemler = sorted(
        json.dumps([str(i.get("id", "")), str(i.get("tarih", "")), str(i.get("tip", "")),
                    str(i.get("banka", "")), str(i.get("kod", "")), f(i.get("miktar")), f(i.get("kur")),
                    round(f(i.get("bsmv")), 2), round(f(i.get("toplam")), 2), str(i.get("not", "") or "")],
                   ensure_ascii=False)
        for i in (veri.get("islemler") or []) if isinstance(i, dict)
    )
    notlar = sorted(
        json.dumps([str(n.get("id", "")), str(n.get("baslik", "")), str(n.get("kategori", "")),
                    str(n.get("icerik", "")), bool(n.get("sabit")), str(n.get("guncelleme", ""))],
                   ensure_ascii=False)
        for n in (veri.get("notlar") or []) if isinstance(n, dict)
    )
    bankalar = sorted(
        (str(k), f((v or {}).get("alis_makas")), f((v or {}).get("satis_makas")))
        for k, v in (veri.get("bankalar") or {}).items()
    )
    manuel = sorted(
        (str(k), f((v or {}).get("alis")), f((v or {}).get("satis")))
        for k, v in (veri.get("manuel_banka_kurlari") or {}).items()
    )
    alarmlar = sorted(
        (str(k), f((v or {}).get("alt")), f((v or {}).get("ust")), str((v or {}).get("banka", "") or ""))
        for k, v in (veri.get("alarmlar") or {}).items()
    )
    return json.dumps([islemler, notlar, bankalar, manuel, alarmlar], ensure_ascii=False)


def veri_bos_mu(veri):
    return not (veri.get("islemler") or veri.get("notlar") or veri.get("manuel_banka_kurlari") or veri.get("alarmlar"))


def kronolojik(islemler):
    """İşlemleri tarih sırasına koyar; aynı dakikadakiler giriş sırasını korur."""
    return [x for _, x in sorted(enumerate(islemler), key=lambda p: (str(p[1].get("tarih", "")), p[0]))]


def portfoy_hesapla(islemler):
    """
    Tarih sıralı ağırlıklı ortalama maliyet.
    Döner: (pozisyonlar, realize_haritasi {islem_id: TL}, uyarilar)
    Gerçekleşen K/Z = satış tutarı (satıştaki banka alış kuru x miktar) - ortalama maliyet x miktar
    """
    poz, realize, uyarilar = {}, {}, []
    for isl in kronolojik(islemler):
        anahtar = (isl.get("banka", ""), isl.get("kod", ""))
        p = poz.setdefault(anahtar, {"miktar": 0.0, "maliyet": 0.0})
        miktar = float(isl.get("miktar", 0) or 0)
        if isl.get("tip") == "ALIŞ":
            p["miktar"] += miktar
            p["maliyet"] += float(isl.get("toplam", 0) or 0)
        elif isl.get("tip") == "SATIŞ":
            if p["miktar"] <= 1e-9:
                uyarilar.append(f"{anahtar[0]} {anahtar[1]} ({isl.get('tarih')}): Elde varlık yokken satış kaydı.")
                realize[isl.get("id")] = 0.0
                continue
            dus = miktar
            if miktar > p["miktar"] + 1e-9:
                uyarilar.append(
                    f"{anahtar[0]} {anahtar[1]} ({isl.get('tarih')}): Satış miktarı ({tr_fmt(miktar, 4)}) "
                    f"eldekinden ({tr_fmt(p['miktar'], 4)}) fazla."
                )
                dus = p["miktar"]
            ort = p["maliyet"] / p["miktar"]
            gelir = dus * float(isl.get("kur", 0) or 0)
            realize[isl.get("id")] = round(gelir - dus * ort, 2)
            p["miktar"] -= dus
            p["maliyet"] -= dus * ort
            if p["miktar"] <= 1e-8:
                p["miktar"] = 0.0
                p["maliyet"] = 0.0
    acik = {k: v for k, v in poz.items() if v["miktar"] > 1e-6}
    return acik, realize, uyarilar
TROY_OZ_GRAM = 31.1034768

NOT_KATEGORILERI = ["Genel", "Döviz", "Altın / Maden", "Banka", "Strateji"]
NOT_MAX_KARAKTER = 2000
ISLEM_NOT_MAX = 140

TR_ALFABE = "0123456789abcçdefgğhıijklmnoöpqrsştuüvwxyz"
TR_HARITA = {ch: idx for idx, ch in enumerate(TR_ALFABE)}

TEMALAR = {
    "dark": {
        "bg": "#070a0e", "card": "#0d141c", "input": "#091017", "table": "#0c131a",
        "table_alt": "#111b25", "header": "#131f2b", "tab_sel": "#162838", "hover": "#122130",
        "btn": "#142536", "btn_hover": "#1b344a", "border": "#1f364d", "border_in": "#244059",
        "grid": "#1c3144", "sel_bg": "#173a54", "sel_fg": "#ffffff",
        "text": "#eef5fc", "strong": "#ffffff", "muted": "#9cb6cc", "muted2": "#6d8499",
        "accent": "#38dcff", "accent_b": "#00d2ff", "amber": "#ffb700",
        "green": "#2ecc71", "red": "#ff5c5c",
        "pri_bg": "#00668a", "pri_hover": "#007ca8", "pri_fg": "#ffffff",
        "dng_bg": "#3a171c", "dng_hover": "#541f27", "dng_fg": "#ff8080",
        "cal_nav": "#132232", "cal_out": "#4b6277", "cal_weekend": "#ff7b7b",
    },
    "light": {
        "bg": "#eef2f6", "card": "#ffffff", "input": "#f8fafc", "table": "#ffffff",
        "table_alt": "#f1f5f9", "header": "#e2e8f0", "tab_sel": "#ffffff", "hover": "#e2e8f0",
        "btn": "#e2e8f0", "btn_hover": "#cbd5e1", "border": "#cbd5e1", "border_in": "#94a3b8",
        "grid": "#e2e8f0", "sel_bg": "#dbeafe", "sel_fg": "#0f172a",
        "text": "#0f172a", "strong": "#0f172a", "muted": "#475569", "muted2": "#64748b",
        "accent": "#0369a1", "accent_b": "#0284c7", "amber": "#b45309",
        "green": "#15803d", "red": "#dc2626",
        "pri_bg": "#0f4c81", "pri_hover": "#0a365c", "pri_fg": "#ffffff",
        "dng_bg": "#fee2e2", "dng_hover": "#fecaca", "dng_fg": "#b91c1c",
        "cal_nav": "#0f4c81", "cal_out": "#94a3b8", "cal_weekend": "#dc2626",
    },
}


def tr_sirala_anahtar(metin):
    s = str(metin).replace("I", "ı").replace("İ", "i").lower()
    return [TR_HARITA.get(ch, 999) for ch in s]


def bankalari_sirala(banka_sozluk):
    return sorted(banka_sozluk.keys(), key=tr_sirala_anahtar)


def tr_fmt(val, dec=2):
    try:
        s = f"{float(val):,.{dec}f}"
        return s.replace(",", "_").replace(".", ",").replace("_", ".")
    except Exception:
        return "0,00"


def ssl_context_olustur():
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


# Takip edilen döviz ve kıymetli maden tanımları
VARLIKLAR = {
    "USD": {"ad": "Amerikan Doları", "tur": "Döviz", "birim": "$", "sembol": "TRY=X", "ondalik": 4},
    "EUR": {"ad": "Euro", "tur": "Döviz", "birim": "€", "sembol": "EURTRY=X", "ondalik": 4},
    "GBP": {"ad": "İngiliz Sterlini", "tur": "Döviz", "birim": "£", "sembol": "GBPTRY=X", "ondalik": 4},
    "CHF": {"ad": "İsviçre Frangı", "tur": "Döviz", "birim": "Fr", "sembol": "CHFTRY=X", "ondalik": 4},
    "CAD": {"ad": "Kanada Doları", "tur": "Döviz", "birim": "C$", "sembol": "CADTRY=X", "ondalik": 4},
    "AUD": {"ad": "Avustralya Doları", "tur": "Döviz", "birim": "A$", "sembol": "AUDTRY=X", "ondalik": 4},
    "JPY": {"ad": "Japon Yeni (100)", "tur": "Döviz", "birim": "¥", "sembol": "JPYTRY=X", "ondalik": 4},
    "SAR": {"ad": "Suudi Riyali", "tur": "Döviz", "birim": "SR", "sembol": "SAR=X", "ondalik": 4},
    "XAU": {"ad": "Gram Altın (Has)", "tur": "Maden", "birim": "gr", "sembol": "GC=F", "ondalik": 2},
    "XAG": {"ad": "Gram Gümüş", "tur": "Maden", "birim": "gr", "sembol": "SI=F", "ondalik": 2},
    "XPT": {"ad": "Gram Platin", "tur": "Maden", "birim": "gr", "sembol": "PL=F", "ondalik": 2},
    "XPD": {"ad": "Gram Paladyum", "tur": "Maden", "birim": "gr", "sembol": "PA=F", "ondalik": 2},
}

# Varsayılan banka profilleri (alfabetik sıralı 20 banka)
VARSAYILAN_BANKALAR = {
    "Akbank": {"alis_makas": 0.70, "satis_makas": 0.70},
    "Albaraka Türk": {"alis_makas": 0.55, "satis_makas": 0.55},
    "DenizBank": {"alis_makas": 0.75, "satis_makas": 0.75},
    "Dünya Katılım": {"alis_makas": 0.45, "satis_makas": 0.45},
    "Enpara": {"alis_makas": 0.45, "satis_makas": 0.45},
    "Fibabanka": {"alis_makas": 0.55, "satis_makas": 0.55},
    "Garanti BBVA": {"alis_makas": 0.75, "satis_makas": 0.75},
    "Halkbank": {"alis_makas": 0.65, "satis_makas": 0.65},
    "ING Türkiye": {"alis_makas": 0.65, "satis_makas": 0.65},
    "İş Bankası": {"alis_makas": 0.70, "satis_makas": 0.70},
    "Kuveyt Türk": {"alis_makas": 0.50, "satis_makas": 0.50},
    "QNB Bank": {"alis_makas": 0.70, "satis_makas": 0.70},
    "Şekerbank": {"alis_makas": 0.70, "satis_makas": 0.70},
    "TEB": {"alis_makas": 0.70, "satis_makas": 0.70},
    "Türkiye Finans": {"alis_makas": 0.55, "satis_makas": 0.55},
    "Vakıf Katılım": {"alis_makas": 0.55, "satis_makas": 0.55},
    "VakıfBank": {"alis_makas": 0.60, "satis_makas": 0.60},
    "Yapı Kredi": {"alis_makas": 0.75, "satis_makas": 0.75},
    "Ziraat Bankası": {"alis_makas": 0.65, "satis_makas": 0.65},
    "Ziraat Katılım": {"alis_makas": 0.55, "satis_makas": 0.55},
}


class SupabaseClient:
    def __init__(self, url, key, session_path):
        self.url = url.rstrip("/")
        self.key = key
        self.session_path = session_path
        self.session = self._oturum_yukle()

    def yapilandirildi_mi(self):
        return bool(
            self.url and "BURAYA_" not in self.url
            and self.key and "BURAYA_" not in self.key
        )

    def giris_yapildi_mi(self):
        return bool(self.session.get("access_token") and self.session.get("user_id"))

    def _oturum_yukle(self):
        if os.path.exists(self.session_path):
            try:
                with open(self.session_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                eski_duz = True
                if isinstance(data, dict) and data.get("format") == "dpapi":
                    data = json.loads(_dpapi(base64.b64decode(data["veri"]), sifrele=False).decode("utf-8"))
                    eski_duz = False
                if isinstance(data, dict):
                    if eski_duz and sys.platform == "win32" and data.get("access_token"):
                        self.session = data
                        self._oturum_kaydet()  # eski düz metin oturumu şifreli biçime taşı
                    return data
            except Exception:
                pass
        return {}

    def _oturum_kaydet(self):
        os.makedirs(os.path.dirname(self.session_path), exist_ok=True)
        kayit = self.session
        if sys.platform == "win32":
            try:
                sifreli = _dpapi(json.dumps(self.session, ensure_ascii=False).encode("utf-8"), sifrele=True)
                kayit = {"format": "dpapi", "veri": base64.b64encode(sifreli).decode("ascii")}
            except Exception:
                kayit = self.session
        tmp = self.session_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kayit, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.session_path)

    def cikis_yap(self):
        self.session = {}
        if os.path.exists(self.session_path):
            try:
                os.remove(self.session_path)
            except Exception:
                pass

    def _istek(self, method, path, payload=None, auth=False, extra_headers=None):
        if not self.yapilandirildi_mi():
            raise RuntimeError("Supabase URL ve API anahtarı henüz tanımlanmamış.")

        headers = {
            "apikey": self.key,
            "Content-Type": "application/json",
        }
        if auth and self.session.get("access_token"):
            headers["Authorization"] = f"Bearer {self.session['access_token']}"
        if extra_headers:
            headers.update(extra_headers)

        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            f"{self.url}{path}",
            data=data,
            headers=headers,
            method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=15, context=ssl_context_olustur()) as resp:
                raw = resp.read().decode("utf-8").strip()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            try:
                err_json = json.loads(body)
                msg = err_json.get("error_description") or err_json.get("msg") or err_json.get("message") or body
            except Exception:
                msg = body or str(e)
            raise RuntimeError(f"HTTP {e.code}: {msg}")
        except Exception as e:
            raise RuntimeError(f"Bağlantı hatası: {e}")

    def giris_yap(self, email, password):
        _, res = self._istek(
            "POST",
            "/auth/v1/token?grant_type=password",
            {"email": email.strip(), "password": password}
        )
        user = res.get("user") or {}
        self.session = {
            "access_token": res.get("access_token", ""),
            "refresh_token": res.get("refresh_token", ""),
            "user_id": user.get("id", ""),
            "email": user.get("email", email.strip()),
        }
        self._oturum_kaydet()
        return self.session["email"]

    def kayit_ol(self, email, password, davet_kodu=""):
        payload = {"email": email.strip(), "password": password}
        if davet_kodu.strip():
            payload["data"] = {"invite_code": davet_kodu.strip().upper()}
        _, res = self._istek("POST", "/auth/v1/signup", payload)
        user = res.get("user") or {}
        if res.get("access_token"):
            self.session = {
                "access_token": res.get("access_token", ""),
                "refresh_token": res.get("refresh_token", ""),
                "user_id": user.get("id", ""),
                "email": user.get("email", email.strip()),
            }
            self._oturum_kaydet()
        return user.get("email", email.strip())

    def token_yenile(self):
        rt = self.session.get("refresh_token")
        if not rt:
            raise RuntimeError("Oturum süresi doldu, lütfen tekrar giriş yapın.")
        try:
            _, res = self._istek(
                "POST",
                "/auth/v1/token?grant_type=refresh_token",
                {"refresh_token": rt}
            )
        except RuntimeError:
            self.cikis_yap()
            raise RuntimeError("Oturum yenilenemedi, lütfen tekrar giriş yapın.")
        if not res or not res.get("access_token"):
            self.cikis_yap()
            raise RuntimeError("Oturum yenilenemedi, lütfen tekrar giriş yapın.")
        self.session["access_token"] = res.get("access_token", "")
        self.session["refresh_token"] = res.get("refresh_token", rt)
        self._oturum_kaydet()

    def buluta_gonder(self, veri):
        if not self.giris_yapildi_mi():
            raise RuntimeError("Buluta göndermek için önce giriş yapmalısınız.")
        payload = {
            "user_id": self.session["user_id"],
            "data": veri,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        headers = {"Prefer": "resolution=merge-duplicates,return=minimal"}
        try:
            self._istek("POST", f"/rest/v1/{SUPABASE_TABLE}?on_conflict=user_id", payload, auth=True, extra_headers=headers)
        except RuntimeError as e:
            if "HTTP 401" in str(e):
                self.token_yenile()
                self._istek("POST", f"/rest/v1/{SUPABASE_TABLE}?on_conflict=user_id", payload, auth=True, extra_headers=headers)
            else:
                raise

    def buluttan_cek(self):
        if not self.giris_yapildi_mi():
            raise RuntimeError("Buluttan çekmek için önce giriş yapmalısınız.")
        path = f"/rest/v1/{SUPABASE_TABLE}?user_id=eq.{self.session['user_id']}&select=data,updated_at"
        try:
            _, rows = self._istek("GET", path, auth=True)
        except RuntimeError as e:
            if "HTTP 401" in str(e):
                self.token_yenile()
                _, rows = self._istek("GET", path, auth=True)
            else:
                raise
        if not rows:
            return None
        return rows[0]


class KurCekmeThread(QThread):
    bitti = pyqtSignal(dict, str)
    hata = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dur = False

    def durdur(self):
        self._dur = True

    def run(self):
        if yf is None:
            self.hata.emit("yfinance kütüphanesi bulunamadı (pip install yfinance).")
            return

        try:
            semboller = list({v["sembol"] for v in VARLIKLAR.values()})
            ham = {}

            df = yf.download(
                tickers=semboller,
                period="5d",
                interval="1d",
                progress=False,
                auto_adjust=False,
                threads=True,
            )

            if self._dur:
                return

            if df is None or df.empty:
                self.hata.emit("Yahoo Finance üzerinden kur verisi alınamadı.")
                return

            close_df = df["Close"] if "Close" in df else df

            for sem in semboller:
                try:
                    seri = close_df[sem].dropna()
                    if not seri.empty:
                        ham[sem] = float(seri.iloc[-1])
                except Exception:
                    continue

            usd_try = ham.get("TRY=X", 0.0)
            sonuc = {}

            for kod, bilgi in VARLIKLAR.items():
                sem = bilgi["sembol"]
                fiyat = ham.get(sem, 0.0)
                if fiyat <= 0:
                    continue

                if bilgi["tur"] == "Maden":
                    if usd_try > 0:
                        sonuc[kod] = round((fiyat * usd_try) / TROY_OZ_GRAM, 4)
                elif kod == "SAR":
                    if usd_try > 0 and fiyat > 0:
                        sonuc[kod] = round(usd_try / fiyat, 4)
                elif kod == "JPY":
                    sonuc[kod] = round(fiyat * 100.0, 4)
                else:
                    sonuc[kod] = round(fiyat, 4)

            if not sonuc:
                self.hata.emit("Geçerli kur bilgisi çözümlenemedi.")
                return

            zaman = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            self.bitti.emit(sonuc, zaman)

        except Exception as e:
            self.hata.emit(f"Kur çekme hatası: {e}")


class BulutIslemThread(QThread):
    bitti = pyqtSignal(str, object)
    hata = pyqtSignal(str, str)

    def __init__(self, sb_client, islem, payload=None, parent=None):
        super().__init__(parent)
        self.sb = sb_client
        self.islem = islem
        self.payload = payload or {}

    def run(self):
        try:
            if self.islem == "giris":
                email = self.sb.giris_yap(self.payload["email"], self.payload["password"])
                self.bitti.emit("giris", email)
            elif self.islem == "kayit":
                email = self.sb.kayit_ol(
                    self.payload["email"],
                    self.payload["password"],
                    self.payload.get("davet_kodu", "")
                )
                self.bitti.emit("kayit", email)
            elif self.islem == "push":
                self.sb.buluta_gonder(self.payload["veri"])
                self.bitti.emit("push", datetime.now().strftime("%d.%m.%Y %H:%M:%S"))
            elif self.islem == "pull":
                kayit = self.sb.buluttan_cek()
                self.bitti.emit("pull", kayit)
        except Exception as e:
            self.hata.emit(self.islem, str(e))


class BankaAyarDialog(QDialog):
    def __init__(self, bankalar, secili_banka="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Banka Makas Ayarları")
        self.setMinimumWidth(460)
        self.bankalar = json.loads(json.dumps(bankalar))

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        self.cmb_banka = QComboBox()
        self.cmb_banka.setMaxVisibleItems(14)
        self._listeyi_doldur(secili_banka)
        self.cmb_banka.currentTextChanged.connect(self._yukle)

        form = QFormLayout()
        form.setSpacing(10)

        self.spn_alis = QDoubleSpinBox()
        self.spn_alis.setRange(0.0, 15.0)
        self.spn_alis.setDecimals(2)
        self.spn_alis.setSuffix(" % (Spot Altı)")

        self.spn_satis = QDoubleSpinBox()
        self.spn_satis.setRange(0.0, 15.0)
        self.spn_satis.setDecimals(2)
        self.spn_satis.setSuffix(" % (Spot Üstü)")

        self.txt_yeni = QLineEdit()
        self.txt_yeni.setPlaceholderText("Listede olmayan banka adı...")
        btn_ekle = QPushButton("+ Banka Ekle")
        btn_ekle.clicked.connect(self._banka_ekle)

        form.addRow("Banka Seç:", self.cmb_banka)
        form.addRow("Banka Alış Makası (Bozdurma):", self.spn_alis)
        form.addRow("Banka Satış Makası (Alma):", self.spn_satis)

        lay.addLayout(form)

        satir = QHBoxLayout()
        satir.addWidget(self.txt_yeni)
        satir.addWidget(btn_ekle)
        lay.addLayout(satir)

        btn_kaydet = QPushButton("Ayarları Kaydet")
        btn_kaydet.setObjectName("AnaButon")
        btn_kaydet.clicked.connect(self._kaydet)
        lay.addWidget(btn_kaydet)

        self._yukle(self.cmb_banka.currentText())

    def _listeyi_doldur(self, secili=""):
        self.cmb_banka.blockSignals(True)
        self.cmb_banka.clear()
        sirali = bankalari_sirala(self.bankalar)
        self.cmb_banka.addItems(sirali)
        if secili in self.bankalar:
            self.cmb_banka.setCurrentText(secili)
        self.cmb_banka.blockSignals(False)

    def _yukle(self, ad):
        if ad in self.bankalar:
            self.spn_alis.setValue(float(self.bankalar[ad].get("alis_makas", 0.5)))
            self.spn_satis.setValue(float(self.bankalar[ad].get("satis_makas", 0.5)))

    def _banka_ekle(self):
        ad = self.txt_yeni.text().strip()
        if not ad:
            return
        if ad not in self.bankalar:
            self.bankalar[ad] = {"alis_makas": 0.60, "satis_makas": 0.60}
        self._listeyi_doldur(ad)
        self._yukle(ad)
        self.txt_yeni.clear()

    def _kaydet(self):
        ad = self.cmb_banka.currentText()
        if ad in self.bankalar:
            self.bankalar[ad]["alis_makas"] = round(self.spn_alis.value(), 2)
            self.bankalar[ad]["satis_makas"] = round(self.spn_satis.value(), 2)
        self.accept()


class KurVeAlarmDialog(QDialog):
    def __init__(self, banka_adi, kod, spot, mevcut_alis, mevcut_satis, manuel_aktif, alarm_bilgi, parent=None):
        super().__init__(parent)
        varlik_ad = VARLIKLAR.get(kod, {}).get("ad", kod)
        dec = VARLIKLAR.get(kod, {}).get("ondalik", 4)
        self.setWindowTitle(f"{banka_adi} — {kod} ({varlik_ad}) Kur ve Alarm")
        self.setMinimumWidth(460)

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        bilgi = QLabel(f"<b>{banka_adi}</b> | <b>{kod} - {varlik_ad}</b>   (Spot: {tr_fmt(spot, dec)} TL)")
        bilgi.setObjectName("DialogBaslik")
        lay.addWidget(bilgi)

        # Bölüm 1: Sabit Banka Kuru
        grp_kur = QGroupBox("Sabit Banka Kuru (İsteğe Bağlı)")
        f_kur = QFormLayout(grp_kur)
        f_kur.setSpacing(8)

        self.chk_manuel = QCheckBox("Bu banka için gerçek alış/satış kurunu elle sabitle")
        self.chk_manuel.setChecked(manuel_aktif)
        self.chk_manuel.toggled.connect(self._durum_guncelle)

        self.spn_alis = QDoubleSpinBox()
        self.spn_alis.setRange(0.0001, 1000000.0)
        self.spn_alis.setDecimals(dec)
        self.spn_alis.setValue(max(mevcut_alis, 0.0001))

        self.spn_satis = QDoubleSpinBox()
        self.spn_satis.setRange(0.0001, 1000000.0)
        self.spn_satis.setDecimals(dec)
        self.spn_satis.setValue(max(mevcut_satis, 0.0001))

        f_kur.addRow(self.chk_manuel)
        f_kur.addRow("Banka Alış (Bozdurma):", self.spn_alis)
        f_kur.addRow("Banka Satış (Alma):", self.spn_satis)
        lay.addWidget(grp_kur)

        # Bölüm 2: Hedef Kur Alarmları
        grp_alarm = QGroupBox("Hedef Kur Alarmları (0 = Kapalı)")
        f_alarm = QFormLayout(grp_alarm)
        f_alarm.setSpacing(8)

        self.spn_alt = QDoubleSpinBox()
        self.spn_alt.setRange(0.0, 1000000.0)
        self.spn_alt.setDecimals(dec)
        self.spn_alt.setValue(float((alarm_bilgi or {}).get("alt", 0.0)))

        self.spn_ust = QDoubleSpinBox()
        self.spn_ust.setRange(0.0, 1000000.0)
        self.spn_ust.setDecimals(dec)
        self.spn_ust.setValue(float((alarm_bilgi or {}).get("ust", 0.0)))

        f_alarm.addRow("Alt Hedef (Alım Fırsatı <=):", self.spn_alt)
        f_alarm.addRow("Üst Hedef (Satış Fırsatı >=):", self.spn_ust)
        lay.addWidget(grp_alarm)

        # Butonlar
        btn_row = QHBoxLayout()
        btn_sifirla = QPushButton("Otomatiğe Dön ve Alarmı Sil")
        btn_sifirla.clicked.connect(self._hepsini_sifirla)
        btn_kaydet = QPushButton("Kaydet")
        btn_kaydet.setObjectName("AnaButon")
        btn_kaydet.clicked.connect(self.accept)
        btn_row.addWidget(btn_sifirla)
        btn_row.addStretch()
        btn_row.addWidget(btn_kaydet)
        lay.addLayout(btn_row)

        self._durum_guncelle(manuel_aktif)

    def _durum_guncelle(self, aktif):
        self.spn_alis.setEnabled(aktif)
        self.spn_satis.setEnabled(aktif)

    def _hepsini_sifirla(self):
        self.chk_manuel.setChecked(False)
        self.spn_alt.setValue(0.0)
        self.spn_ust.setValue(0.0)
        self.accept()


class DodniYatirimApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1340, 860)
        self.setMinimumSize(1140, 740)
        self.kur_thread = None
        self.bulut_thread = None
        self.secili_not_id = None
        self._bekleyen_bulut = None  # ("push"/"pull", sessiz)
        self._bulut_sessiz = False
        self.tetiklenen_alarmlar = self._alarm_durum_oku()

        eski_veriyi_tasi()
        self.sb = SupabaseClient(SUPABASE_URL, SUPABASE_ANON_KEY, SESSION_FILE)
        self.veri = self._veri_yukle()
        self._arayuz_kur()
        self._stil_uygula()
        self._bulut_durum_guncelle()
        self._ekrani_guncelle()

        self.oto_timer = QTimer(self)
        self.oto_timer.timeout.connect(self.kurlari_guncelle)

        self.kurlari_guncelle()
        if self.sb.yapilandirildi_mi() and self.sb.giris_yapildi_mi():
            QTimer.singleShot(1500, lambda: self._buluttan_cek_baslat(sessiz=True))

    def _alarm_durum_oku(self):
        try:
            with open(ALARM_DURUM_FILE, "r", encoding="utf-8") as f:
                return set(str(x) for x in json.load(f))
        except Exception:
            return set()

    def _alarm_durum_kaydet(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = ALARM_DURUM_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sorted(self.tetiklenen_alarmlar), f, ensure_ascii=False)
            os.replace(tmp, ALARM_DURUM_FILE)
        except Exception:
            pass

    def _varsayilan_veri(self):
        return {
            "bankalar": json.loads(json.dumps(VARSAYILAN_BANKALAR)),
            "spot_kurlar": {},
            "manuel_banka_kurlari": {},  # {"Banka|KOD": {"alis": x, "satis": y}}
            "alarmlar": {},              # {"KOD": {"alt": x, "ust": y}}
            "islemler": [],              # [..., "not": "kısa işlem notu"]
            "notlar": [],                # [{"id", "baslik", "kategori", "icerik", "sabit", "olusturma", "guncelleme"}]
            "son_guncelleme": "-",
            "son_bulut_esitleme": "-",
            "otomatik_esitle": False,
            "tema": "dark",
        }

    def _veri_yukle(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        baz = self._varsayilan_veri()
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, "r", encoding="utf-8") as f:
                    yuklenen = json.load(f)
                baz.update(yuklenen)
            except Exception:
                pass
        return self._bankalari_birlestir(baz)

    def _bankalari_birlestir(self, veri_obj):
        mevcut = veri_obj.get("bankalar", {})
        birlesik = {}
        for b_ad, b_ayar in VARSAYILAN_BANKALAR.items():
            birlesik[b_ad] = mevcut.get(b_ad, dict(b_ayar))
        for b_ad, b_ayar in mevcut.items():
            if b_ad not in birlesik:
                birlesik[b_ad] = b_ayar
        sirali = {ad: birlesik[ad] for ad in bankalari_sirala(birlesik)}
        veri_obj["bankalar"] = sirali
        veri_obj.setdefault("manuel_banka_kurlari", {})
        veri_obj.setdefault("alarmlar", {})
        if not isinstance(veri_obj.get("islemler"), list):
            veri_obj["islemler"] = []
        if not isinstance(veri_obj.get("notlar"), list):
            veri_obj["notlar"] = []
        return veri_obj

    def _veri_kaydet(self, buluta_it=False):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.veri, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DATA_FILE)
        if buluta_it and self.veri.get("otomatik_esitle") and self.sb.giris_yapildi_mi():
            self._bulut_gonder_baslat(sessiz=True)

    def _tema_adi(self):
        t = str(self.veri.get("tema", "dark")).lower()
        return t if t in TEMALAR else "dark"

    def _renk(self):
        return TEMALAR[self._tema_adi()]

    def _tema_degistir(self):
        self.veri["tema"] = "light" if self._tema_adi() == "dark" else "dark"
        self._veri_kaydet(buluta_it=False)
        self._stil_uygula()
        self._bulut_durum_guncelle()
        self._ekrani_guncelle()

    def _stil_uygula(self):
        c = self._renk()
        self.setStyleSheet(f"""
            QMainWindow, QDialog {{
                background-color: {c['bg']};
                color: {c['text']};
            }}
            QWidget {{
                color: {c['text']};
            }}
            QLabel, QCheckBox {{
                background-color: transparent;
            }}
            QLabel#Baslik, QLabel#DialogBaslik {{
                color: {c['amber']};
            }}
            QLabel#Soluk {{
                color: {c['muted']};
            }}
            QLabel#KartDeger {{
                color: {c['strong']};
            }}
            QLabel#Uyari {{
                color: {c['muted2']};
                font-size: 11px;
            }}
            QCheckBox {{
                spacing: 6px;
            }}
            QCheckBox::indicator {{
                width: 16px;
                height: 16px;
                border-radius: 3px;
                border: 1px solid {c['border_in']};
                background-color: {c['input']};
            }}
            QCheckBox::indicator:checked {{
                background-color: {c['pri_bg']};
                border-color: {c['accent_b']};
            }}
            QGroupBox {{
                background-color: {c['card']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                margin-top: 12px;
                padding: 14px 12px 12px 12px;
                font-weight: bold;
                color: {c['accent']};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
            }}
            QFrame#Kart {{
                background-color: {c['card']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 8px 10px;
            }}
            QPushButton {{
                background-color: {c['btn']};
                border: 1px solid {c['border_in']};
                border-radius: 6px;
                padding: 7px 14px;
                min-height: 20px;
                color: {c['text']};
            }}
            QPushButton:hover {{
                border-color: {c['accent_b']};
                background-color: {c['btn_hover']};
            }}
            QPushButton:disabled {{
                color: {c['muted2']};
                border-color: {c['border']};
            }}
            QPushButton#AnaButon {{
                background-color: {c['pri_bg']};
                border-color: {c['accent_b']};
                color: {c['pri_fg']};
            }}
            QPushButton#AnaButon:hover {{
                background-color: {c['pri_hover']};
            }}
            QPushButton#TehlikeButon {{
                background-color: {c['dng_bg']};
                border-color: {c['red']};
                color: {c['dng_fg']};
            }}
            QPushButton#TehlikeButon:hover {{
                background-color: {c['dng_hover']};
                color: {c['strong']};
            }}
            QComboBox, QDoubleSpinBox, QLineEdit, QTextEdit, QDateEdit {{
                background-color: {c['input']};
                border: 1px solid {c['border_in']};
                border-radius: 5px;
                padding: 5px 9px;
                color: {c['strong']};
            }}
            QComboBox, QDoubleSpinBox, QLineEdit, QDateEdit {{
                min-height: 22px;
            }}
            QComboBox:hover, QDoubleSpinBox:hover, QLineEdit:hover, QTextEdit:hover, QTextEdit:focus, QDateEdit:hover, QDateEdit:focus {{
                border-color: {c['accent_b']};
            }}
            QMenu {{
                background-color: {c['card']};
                color: {c['text']};
                border: 1px solid {c['accent_b']};
                padding: 4px;
            }}
            QMenu::item {{
                padding: 5px 18px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background-color: {c['sel_bg']};
                color: {c['sel_fg']};
            }}
            QCalendarWidget QWidget {{
                background-color: {c['card']};
                color: {c['text']};
                alternate-background-color: {c['header']};
            }}
            QCalendarWidget QWidget#qt_calendar_navigationbar {{
                background-color: {c['cal_nav']};
                padding: 4px;
            }}
            QCalendarWidget QToolButton {{
                color: #ffffff;
                background-color: transparent;
                border: none;
                border-radius: 4px;
                padding: 4px 8px;
                font-weight: bold;
            }}
            QCalendarWidget QToolButton:hover {{
                background-color: rgba(255, 255, 255, 0.16);
            }}
            QCalendarWidget QToolButton::menu-indicator {{
                subcontrol-position: right center;
                subcontrol-origin: padding;
                right: 2px;
            }}
            QCalendarWidget QSpinBox {{
                background-color: {c['input']};
                color: {c['strong']};
                border: 1px solid {c['border_in']};
                border-radius: 4px;
                padding: 2px 6px;
            }}
            QCalendarWidget QAbstractItemView:enabled {{
                background-color: {c['table']};
                color: {c['text']};
                selection-background-color: {c['pri_bg']};
                selection-color: #ffffff;
                outline: 0;
            }}
            QCalendarWidget QAbstractItemView:disabled {{
                color: {c['cal_out']};
            }}
            QListWidget {{
                background-color: {c['input']};
                border: 1px solid {c['border']};
                border-radius: 6px;
                padding: 4px;
                color: {c['text']};
                outline: 0;
            }}
            QListWidget::item {{
                padding: 8px 10px;
                border-bottom: 1px solid {c['grid']};
                border-radius: 4px;
            }}
            QListWidget::item:hover {{
                background-color: {c['hover']};
            }}
            QListWidget::item:selected {{
                background-color: {c['sel_bg']};
                color: {c['sel_fg']};
                border: 1px solid {c['accent_b']};
            }}
            QComboBox QAbstractItemView {{
                background-color: {c['card']};
                color: {c['text']};
                border: 1px solid {c['accent_b']};
                selection-background-color: {c['sel_bg']};
                selection-color: {c['sel_fg']};
                padding: 4px;
                outline: 0;
            }}
            QTableWidget {{
                background-color: {c['table']};
                alternate-background-color: {c['table_alt']};
                gridline-color: {c['grid']};
                border: 1px solid {c['border']};
                color: {c['text']};
                selection-background-color: {c['sel_bg']};
                selection-color: {c['sel_fg']};
            }}
            QHeaderView::section {{
                background-color: {c['header']};
                color: {c['accent']};
                padding: 6px 4px;
                border: 1px solid {c['border']};
                font-weight: bold;
            }}
            QTabWidget::pane {{
                border: 1px solid {c['border']};
                background-color: {c['table']};
                top: -1px;
            }}
            QTabBar::tab {{
                background: {c['card']};
                color: {c['muted']};
                padding: 8px 18px;
                margin-right: 4px;
                border: 1px solid {c['border']};
                border-bottom: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }}
            QTabBar::tab:hover {{
                color: {c['strong']};
                background: {c['hover']};
            }}
            QTabBar::tab:selected {{
                background: {c['tab_sel']};
                color: {c['amber']};
                border-color: {c['border_in']};
            }}
        """)

        if hasattr(self, "btn_tema"):
            self.btn_tema.setText("☀ Aydınlık" if self._tema_adi() == "dark" else "☾ Karanlık")

        if hasattr(self, "dt_islem") and self.dt_islem.calendarWidget() is not None:
            cal = self.dt_islem.calendarWidget()
            header_fmt = QTextCharFormat()
            header_fmt.setBackground(QColor(c["header"]))
            header_fmt.setForeground(QColor(c["accent"]))
            fnt = QFont()
            fnt.setBold(True)
            header_fmt.setFont(fnt)
            cal.setHeaderTextFormat(header_fmt)

            weekday_fmt = QTextCharFormat()
            weekday_fmt.setForeground(QColor(c["text"]))
            for gun in (Qt.Monday, Qt.Tuesday, Qt.Wednesday, Qt.Thursday, Qt.Friday):
                cal.setWeekdayTextFormat(gun, weekday_fmt)

            weekend_fmt = QTextCharFormat()
            weekend_fmt.setForeground(QColor(c["cal_weekend"]))
            for gun in (Qt.Saturday, Qt.Sunday):
                cal.setWeekdayTextFormat(gun, weekend_fmt)

    def _arayuz_kur(self):
        merkez = QWidget()
        self.setCentralWidget(merkez)
        ana = QVBoxLayout(merkez)
        ana.setContentsMargins(14, 12, 14, 12)
        ana.setSpacing(10)

        # Üst Başlık ve Kontroller
        ust = QHBoxLayout()
        ust.setSpacing(10)
        baslik = QLabel("DODNI // YATIRIM")
        baslik.setFont(QFont("Segoe UI", 12, QFont.Bold))
        baslik.setObjectName("Baslik")
        ust.addWidget(baslik)
        ust.addStretch()

        self.lbl_durum = QLabel("Son Güncelleme: -")
        self.lbl_durum.setObjectName("Soluk")
        ust.addWidget(self.lbl_durum)

        ust.addWidget(QLabel("İzlenen Banka:"))
        self.cmb_aktif_banka = QComboBox()
        self.cmb_aktif_banka.setMinimumWidth(165)
        self.cmb_aktif_banka.setMaxVisibleItems(14)
        self.cmb_aktif_banka.addItems(bankalari_sirala(self.veri["bankalar"]))
        self.cmb_aktif_banka.currentTextChanged.connect(self._ekrani_guncelle)
        ust.addWidget(self.cmb_aktif_banka)

        btn_makas = QPushButton("Banka Makasları")
        btn_makas.clicked.connect(self._banka_ayarlari_ac)
        ust.addWidget(btn_makas)

        self.btn_yenile = QPushButton("Kurları Güncelle")
        self.btn_yenile.setObjectName("AnaButon")
        self.btn_yenile.clicked.connect(self.kurlari_guncelle)
        ust.addWidget(self.btn_yenile)

        self.cmb_oto = QComboBox()
        self.cmb_oto.addItems(["Oto: Kapalı", "Oto: 5 dk", "Oto: 15 dk", "Oto: 30 dk"])
        self.cmb_oto.setToolTip("Kurları ve alarmları belirli aralıklarla otomatik günceller")
        self.cmb_oto.currentIndexChanged.connect(self._oto_ayar_degisti)
        ust.addWidget(self.cmb_oto)

        self.btn_tema = QPushButton("☀ Aydınlık")
        self.btn_tema.setToolTip("Aydınlık / Karanlık tema arasında geçiş yap")
        self.btn_tema.clicked.connect(self._tema_degistir)
        ust.addWidget(self.btn_tema)

        ana.addLayout(ust)

        # Özet Kartları
        kartlar = QHBoxLayout()
        kartlar.setSpacing(10)
        self.lbl_toplam_banka = self._kart_olustur(kartlar, "BANKA BOZDURMA DEĞERİ")
        self.lbl_toplam_spot = self._kart_olustur(kartlar, "SERBEST PİYASA (SPOT)")
        self.lbl_toplam_maliyet = self._kart_olustur(kartlar, "TOPLAM MALİYET (BSMV)")
        self.lbl_net_kz = self._kart_olustur(kartlar, "AÇIK POZİSYON K/Z")
        self.lbl_realize = self._kart_olustur(kartlar, "GERÇEKLEŞEN K/Z")
        self.lbl_makas_fark = self._kart_olustur(kartlar, "BANKA MAKAS FARKI")
        ana.addLayout(kartlar)

        # Hızlı İşlem Barı (2 satırlı ferah yerleşim: işlem alanları + kısa not)
        islem_frame = QFrame()
        islem_frame.setObjectName("Kart")
        islem_dis = QVBoxLayout(islem_frame)
        islem_dis.setContentsMargins(6, 4, 6, 4)
        islem_dis.setSpacing(8)

        islem_satir1 = QHBoxLayout()
        islem_satir1.setSpacing(9)

        self.cmb_islem_tip = QComboBox()
        self.cmb_islem_tip.setMinimumWidth(85)
        self.cmb_islem_tip.addItems(["ALIŞ", "SATIŞ"])

        self.cmb_islem_banka = QComboBox()
        self.cmb_islem_banka.setMinimumWidth(160)
        self.cmb_islem_banka.setMaxVisibleItems(14)
        self.cmb_islem_banka.addItems(bankalari_sirala(self.veri["bankalar"]))

        self.cmb_islem_varlik = QComboBox()
        self.cmb_islem_varlik.setMinimumWidth(205)
        self.cmb_islem_varlik.setMaxVisibleItems(14)
        for k, v in VARLIKLAR.items():
            self.cmb_islem_varlik.addItem(f"{k} - {v['ad']}", k)
        self.cmb_islem_varlik.currentIndexChanged.connect(self._varsayilan_kuru_doldur)
        self.cmb_islem_banka.currentIndexChanged.connect(self._varsayilan_kuru_doldur)
        self.cmb_islem_tip.currentIndexChanged.connect(self._varsayilan_kuru_doldur)

        self.spn_miktar = QDoubleSpinBox()
        self.spn_miktar.setMinimumWidth(155)
        self.spn_miktar.setRange(0.0001, 100000000.0)
        self.spn_miktar.setDecimals(4)
        self.spn_miktar.setValue(100.0)
        self.spn_miktar.setPrefix("Miktar: ")

        self.spn_kur = QDoubleSpinBox()
        self.spn_kur.setMinimumWidth(190)
        self.spn_kur.setRange(0.0001, 1000000.0)
        self.spn_kur.setDecimals(4)
        self.spn_kur.setPrefix("Kur: ")

        self.chk_bsmv = QCheckBox("BSMV (%0,2)")
        self.chk_bsmv.setChecked(True)

        self.dt_islem = QDateEdit(QDate.currentDate())
        self.dt_islem.setCalendarPopup(True)
        self.dt_islem.setDisplayFormat("dd.MM.yyyy")
        self.dt_islem.setMinimumWidth(125)
        self.dt_islem.setMaximumDate(QDate.currentDate().addDays(1))
        self.dt_islem.setToolTip("İşlem tarihi (geçmiş tarihli işlem girebilirsiniz)")

        for w in [
            self.cmb_islem_tip, self.cmb_islem_banka, self.cmb_islem_varlik,
            self.spn_miktar, self.spn_kur, self.dt_islem, self.chk_bsmv
        ]:
            islem_satir1.addWidget(w)

        islem_satir2 = QHBoxLayout()
        islem_satir2.setSpacing(9)

        lbl_not = QLabel("İşlem Notu:")
        lbl_not.setObjectName("Soluk")
        self.txt_islem_not = QLineEdit()
        self.txt_islem_not.setMaxLength(ISLEM_NOT_MAX)
        self.txt_islem_not.setPlaceholderText("İsteğe bağlı tek satırlık not (örn. Maaş günü kademeli alım, hedef bozdurma)...")

        btn_islem_ekle = QPushButton("İşlemi Kaydet")
        btn_islem_ekle.setObjectName("AnaButon")
        btn_islem_ekle.setMinimumWidth(135)
        btn_islem_ekle.clicked.connect(self._islem_kaydet)

        islem_satir2.addWidget(lbl_not)
        islem_satir2.addWidget(self.txt_islem_not, 1)
        islem_satir2.addWidget(btn_islem_ekle)

        islem_dis.addLayout(islem_satir1)
        islem_dis.addLayout(islem_satir2)
        ana.addWidget(islem_frame)

        # Sekmeler (DPI uyumlu font doğrudan tabBar'a atanır)
        self.sekmeler = QTabWidget()
        tab_font = QFont("Segoe UI", 10)
        tab_font.setBold(True)
        self.sekmeler.tabBar().setFont(tab_font)
        self.sekmeler.tabBar().setElideMode(Qt.ElideNone)
        self.sekmeler.tabBar().setUsesScrollButtons(False)
        self.sekmeler.tabBar().setExpanding(False)

        # Sekme 1: Canlı Kurlar
        tab_kurlar = QWidget()
        k_lay = QVBoxLayout(tab_kurlar)
        k_lay.setContentsMargins(8, 8, 8, 8)
        k_lay.setSpacing(6)

        ipucu = QLabel(
            "Banka kurları makas ayarına göre TAHMİNİDİR. Gerçek kuru sabitlemek veya hedef alarm kurmak için "
            "satıra çift tıklayın (alarm, o an seçili bankaya göre kurulur)."
        )
        ipucu.setObjectName("Soluk")
        ipucu.setWordWrap(True)
        k_lay.addWidget(ipucu)

        self.tbl_kurlar = self._tablo_olustur([
            "Kod", "Varlık", "Tür",
            "Serbest Piyasa\n(Spot)", "Banka Alış\n(Bozdurma)*",
            "Banka Satış\n(Alma)*", "Makas\n(TL)", "Makas\n(%)", "Hedef / Durum"
        ])
        self.tbl_kurlar.cellDoubleClicked.connect(self._kur_satir_cift_tikla)
        k_lay.addWidget(self.tbl_kurlar)
        self.sekmeler.addTab(tab_kurlar, "Canlı Kurlar")

        # Sekme 2: Banka Varlıklarım
        self.tbl_portfoy = self._tablo_olustur([
            "Banka", "Varlık", "Miktar", "Ort. Maliyet\n(TL)",
            "Banka Alış\nKuru", "Toplam Maliyet\n(TL)",
            "Bozdurma Değeri\n(TL)", "Net K/Z\n(TL)", "K/Z\n(%)"
        ])
        self.sekmeler.addTab(self.tbl_portfoy, "Banka Varlıklarım")

        # Sekme 3: İşlem Geçmişi
        tab_gecmis = QWidget()
        g_lay = QVBoxLayout(tab_gecmis)
        g_lay.setContentsMargins(8, 8, 8, 8)
        g_lay.setSpacing(6)

        gecmis_ipucu = QLabel("İpucu: Bir işlem satırına çift tıklayarak veya 'Notu Düzenle' butonuna basarak işlem notunu güncelleyebilirsiniz.")
        gecmis_ipucu.setObjectName("Soluk")
        g_lay.addWidget(gecmis_ipucu)

        self.tbl_islemler = self._tablo_olustur([
            "Tarih", "İşlem", "Banka", "Varlık", "Miktar",
            "Birim Kur\n(TL)", "BSMV\n(TL)", "Toplam Tutar\n(TL)", "Gerçekleşen\nK/Z (TL)", "Not"
        ])
        self.tbl_islemler.cellDoubleClicked.connect(self._islem_notu_duzenle)
        g_lay.addWidget(self.tbl_islemler)

        gecmis_btn_row = QHBoxLayout()
        gecmis_btn_row.addStretch()
        btn_not_duzenle = QPushButton("Seçili İşlem Notunu Düzenle")
        btn_not_duzenle.clicked.connect(self._islem_notu_duzenle)
        btn_sil = QPushButton("Seçili İşlemi Sil")
        btn_sil.setObjectName("TehlikeButon")
        btn_sil.clicked.connect(self._secili_islemi_sil)
        gecmis_btn_row.addWidget(btn_not_duzenle)
        gecmis_btn_row.addWidget(btn_sil)
        g_lay.addLayout(gecmis_btn_row)
        self.sekmeler.addTab(tab_gecmis, "İşlem Geçmişi")

        # Sekme 4: Yatırım Notları
        tab_notlar = self._notlar_sekmesi_olustur()
        self.sekmeler.addTab(tab_notlar, "Notlar")

        # Sekme 5: Yedekleme ve Bulut Senkronizasyonu
        tab_yedek = self._yedek_bulut_sekmesi_olustur()
        self.sekmeler.addTab(tab_yedek, "Yedek ve Bulut")

        ana.addWidget(self.sekmeler)

        lbl_uyari = QLabel(YASAL_UYARI)
        lbl_uyari.setWordWrap(True)
        lbl_uyari.setObjectName("Uyari")
        ana.addWidget(lbl_uyari)

    def _oto_ayar_degisti(self, idx):
        self.oto_timer.stop()
        dakikalar = {1: 5, 2: 15, 3: 30}
        if idx in dakikalar:
            self.oto_timer.start(dakikalar[idx] * 60 * 1000)
            self.lbl_durum.setText(f"Otomatik güncelleme: {dakikalar[idx]} dakikada bir")

    def _notlar_sekmesi_olustur(self):
        tab = QWidget()
        ana = QHBoxLayout(tab)
        ana.setContentsMargins(12, 12, 12, 12)
        ana.setSpacing(14)

        # Sol Panel: Not Listesi ve Filtreler
        grp_liste = QGroupBox("Kayıtlı Notlar")
        sol = QVBoxLayout(grp_liste)
        sol.setSpacing(8)

        filtre_row = QHBoxLayout()
        filtre_row.setSpacing(8)
        self.txt_not_ara = QLineEdit()
        self.txt_not_ara.setPlaceholderText("Notlarda ara...")
        self.txt_not_ara.textChanged.connect(self._not_listesini_yenile)

        self.cmb_not_filtre = QComboBox()
        self.cmb_not_filtre.addItems(["Tümü"] + NOT_KATEGORILERI)
        self.cmb_not_filtre.currentTextChanged.connect(self._not_listesini_yenile)

        filtre_row.addWidget(self.txt_not_ara, 2)
        filtre_row.addWidget(self.cmb_not_filtre, 1)
        sol.addLayout(filtre_row)

        self.lst_notlar = QListWidget()
        self.lst_notlar.itemSelectionChanged.connect(self._not_secildi)
        sol.addWidget(self.lst_notlar)

        btn_yeni_not = QPushButton("+ Yeni Not")
        btn_yeni_not.setObjectName("AnaButon")
        btn_yeni_not.clicked.connect(self._yeni_not_hazirla)
        sol.addWidget(btn_yeni_not)

        # Sağ Panel: Not Düzenleyici
        grp_editor = QGroupBox("Not Düzenleyici")
        sag = QVBoxLayout(grp_editor)
        sag.setSpacing(10)

        ust_row = QHBoxLayout()
        ust_row.setSpacing(8)

        self.txt_not_baslik = QLineEdit()
        self.txt_not_baslik.setMaxLength(120)
        self.txt_not_baslik.setPlaceholderText("Not başlığı (örn. Aralık Altın Stratejisi)...")

        self.cmb_not_kategori = QComboBox()
        self.cmb_not_kategori.setMinimumWidth(135)
        self.cmb_not_kategori.addItems(NOT_KATEGORILERI)

        self.chk_not_sabit = QCheckBox("Üste Sabitle")

        ust_row.addWidget(self.txt_not_baslik, 3)
        ust_row.addWidget(self.cmb_not_kategori, 1)
        ust_row.addWidget(self.chk_not_sabit)
        sag.addLayout(ust_row)

        self.txt_not_icerik = QTextEdit()
        self.txt_not_icerik.setPlaceholderText(
            "Hedef seviyeler, banka makas gözlemleri, alım-satım planları veya hatırlatmalarınızı buraya yazın..."
        )
        self.txt_not_icerik.textChanged.connect(self._not_karakter_sayaci_guncelle)
        sag.addWidget(self.txt_not_icerik)

        alt_row = QHBoxLayout()
        alt_row.setSpacing(8)

        self.lbl_not_bilgi = QLabel(f"Yeni not  |  0 / {NOT_MAX_KARAKTER} karakter")
        self.lbl_not_bilgi.setObjectName("Soluk")

        self.btn_not_sil = QPushButton("Notu Sil")
        self.btn_not_sil.setObjectName("TehlikeButon")
        self.btn_not_sil.setEnabled(False)
        self.btn_not_sil.clicked.connect(self._not_sil)

        btn_not_kaydet = QPushButton("Notu Kaydet")
        btn_not_kaydet.setObjectName("AnaButon")
        btn_not_kaydet.clicked.connect(self._not_kaydet)

        alt_row.addWidget(self.lbl_not_bilgi)
        alt_row.addStretch()
        alt_row.addWidget(self.btn_not_sil)
        alt_row.addWidget(btn_not_kaydet)
        sag.addLayout(alt_row)

        ana.addWidget(grp_liste, 2)
        ana.addWidget(grp_editor, 3)
        return tab

    def _sirali_notlar(self):
        notlar = self.veri.get("notlar", [])
        return sorted(
            notlar,
            key=lambda n: (1 if n.get("sabit") else 0, str(n.get("guncelleme", ""))),
            reverse=True,
        )

    def _not_listesini_yenile(self):
        if not hasattr(self, "lst_notlar"):
            return
        arama = self.txt_not_ara.text().strip().lower()
        filtre = self.cmb_not_filtre.currentText()

        self.lst_notlar.blockSignals(True)
        self.lst_notlar.clear()

        secilecek_satir = -1
        for n in self._sirali_notlar():
            kat = n.get("kategori", "Genel")
            if filtre != "Tümü" and kat != filtre:
                continue
            baslik = str(n.get("baslik", "")).strip() or "(Başlıksız Not)"
            icerik = str(n.get("icerik", ""))
            if arama and (arama not in baslik.lower() and arama not in icerik.lower() and arama not in kat.lower()):
                continue

            on_ek = "★ " if n.get("sabit") else ""
            tarih = n.get("guncelleme", n.get("olusturma", "-"))
            ozet = " ".join(icerik.split())
            if len(ozet) > 58:
                ozet = ozet[:58] + "..."
            metin = f"{on_ek}{baslik}\n[{kat}] • {tarih}" + (f"\n{ozet}" if ozet else "")

            item = QListWidgetItem(metin)
            item.setData(Qt.UserRole, n.get("id"))
            if n.get("sabit"):
                item.setForeground(QColor(self._renk()["amber"]))
            self.lst_notlar.addItem(item)
            if n.get("id") == self.secili_not_id:
                secilecek_satir = self.lst_notlar.count() - 1

        if secilecek_satir >= 0:
            self.lst_notlar.setCurrentRow(secilecek_satir)
        self.lst_notlar.blockSignals(False)
        self._not_karakter_sayaci_guncelle()

    def _not_secildi(self):
        item = self.lst_notlar.currentItem()
        if not item:
            return
        not_id = item.data(Qt.UserRole)
        bulunan = next((n for n in self.veri.get("notlar", []) if n.get("id") == not_id), None)
        if not bulunan:
            return

        self.secili_not_id = not_id
        self.txt_not_baslik.setText(bulunan.get("baslik", ""))
        kat = bulunan.get("kategori", "Genel")
        if kat in NOT_KATEGORILERI:
            self.cmb_not_kategori.setCurrentText(kat)
        self.chk_not_sabit.setChecked(bool(bulunan.get("sabit", False)))
        self.txt_not_icerik.setPlainText(bulunan.get("icerik", ""))
        self.btn_not_sil.setEnabled(True)
        self._not_karakter_sayaci_guncelle()

    def _yeni_not_hazirla(self):
        self.secili_not_id = None
        self.lst_notlar.blockSignals(True)
        self.lst_notlar.clearSelection()
        self.lst_notlar.setCurrentRow(-1)
        self.lst_notlar.blockSignals(False)
        self.txt_not_baslik.clear()
        self.cmb_not_kategori.setCurrentText("Genel")
        self.chk_not_sabit.setChecked(False)
        self.txt_not_icerik.clear()
        self.btn_not_sil.setEnabled(False)
        self.txt_not_baslik.setFocus()
        self._not_karakter_sayaci_guncelle()

    def _not_karakter_sayaci_guncelle(self):
        if not hasattr(self, "lbl_not_bilgi"):
            return
        uzunluk = len(self.txt_not_icerik.toPlainText())
        durum = "Yeni not"
        if self.secili_not_id:
            bulunan = next((n for n in self.veri.get("notlar", []) if n.get("id") == self.secili_not_id), None)
            if bulunan:
                durum = f"Son güncelleme: {bulunan.get('guncelleme', '-')}"
        self.lbl_not_bilgi.setText(f"{durum}  |  {uzunluk} / {NOT_MAX_KARAKTER} karakter")
        c = self._renk()
        self.lbl_not_bilgi.setStyleSheet(f"color: {c['red']};" if uzunluk > NOT_MAX_KARAKTER else f"color: {c['muted']};")

    def _not_kaydet(self):
        baslik = self.txt_not_baslik.text().strip()
        icerik = self.txt_not_icerik.toPlainText().strip()
        kategori = self.cmb_not_kategori.currentText()
        sabit = self.chk_not_sabit.isChecked()

        if not baslik and not icerik:
            QMessageBox.warning(self, "Eksik Bilgi", "Kaydetmek için en az başlık veya not içeriği girin.")
            return
        if len(icerik) > NOT_MAX_KARAKTER:
            QMessageBox.warning(
                self, "Karakter Sınırı",
                f"Not içeriği en fazla {NOT_MAX_KARAKTER} karakter olabilir (mevcut: {len(icerik)})."
            )
            return

        if not baslik:
            baslik = icerik.splitlines()[0][:50]

        simdi = datetime.now().strftime("%Y-%m-%d %H:%M")
        notlar = self.veri.setdefault("notlar", [])

        if self.secili_not_id:
            bulunan = next((n for n in notlar if n.get("id") == self.secili_not_id), None)
            if bulunan:
                bulunan["baslik"] = baslik
                bulunan["kategori"] = kategori
                bulunan["icerik"] = icerik
                bulunan["sabit"] = sabit
                bulunan["guncelleme"] = simdi
            else:
                self.secili_not_id = None

        if not self.secili_not_id:
            yeni_id = str(uuid.uuid4())[:8]
            notlar.append({
                "id": yeni_id,
                "baslik": baslik,
                "kategori": kategori,
                "icerik": icerik,
                "sabit": sabit,
                "olusturma": simdi,
                "guncelleme": simdi,
            })
            self.secili_not_id = yeni_id

        self.txt_not_baslik.setText(baslik)
        self.btn_not_sil.setEnabled(True)
        self._veri_kaydet(buluta_it=True)
        self._not_listesini_yenile()

    def _not_sil(self):
        if not self.secili_not_id:
            return
        cevap = QMessageBox.question(
            self, "Notu Sil",
            "Seçili notu kalıcı olarak silmek istiyor musunuz?",
            QMessageBox.Yes | QMessageBox.No
        )
        if cevap != QMessageBox.Yes:
            return
        self.veri["notlar"] = [n for n in self.veri.get("notlar", []) if n.get("id") != self.secili_not_id]
        self._veri_kaydet(buluta_it=True)
        self._yeni_not_hazirla()
        self._not_listesini_yenile()

    def _yedek_bulut_sekmesi_olustur(self):
        tab = QWidget()
        ana = QHBoxLayout(tab)
        ana.setContentsMargins(12, 12, 12, 12)
        ana.setSpacing(14)

        # Sol Panel: Yerel Yedekleme
        grp_yerel = QGroupBox("Yerel Yedekleme ve Geri Yükleme")
        y_lay = QVBoxLayout(grp_yerel)
        y_lay.setSpacing(10)

        aciklama = QLabel(
            "Tüm işlemleriniz, notlarınız, banka makas ayarlarınız, sabit kurlarınız ve alarmlarınız yerel olarak "
            "data/yatirim_data.json dosyasında saklanır. Düzenli yedek alabilir veya başka bir bilgisayara taşıyabilirsiniz."
        )
        aciklama.setWordWrap(True)
        aciklama.setObjectName("Soluk")
        y_lay.addWidget(aciklama)

        btn_json = QPushButton("JSON Yedek Al (.json)")
        btn_json.setObjectName("AnaButon")
        btn_json.clicked.connect(self._json_yedek_al)

        btn_zip = QPushButton("Tam Klasör Yedeği Al (.zip)")
        btn_zip.clicked.connect(self._zip_yedek_al)

        btn_yukle = QPushButton("Yedekten Geri Yükle (.json / .zip)")
        btn_yukle.clicked.connect(self._yedekten_geri_yukle)

        btn_klasor = QPushButton("Veri Klasörünü Aç")
        btn_klasor.clicked.connect(self._veri_klasorunu_ac)

        for b in [btn_json, btn_zip, btn_yukle, btn_klasor]:
            y_lay.addWidget(b)
        y_lay.addStretch()

        # Sağ Panel: Supabase Bulut Senkronizasyonu
        grp_bulut = QGroupBox("Supabase Bulut Senkronizasyonu (PC + Mobil)")
        b_lay = QVBoxLayout(grp_bulut)
        b_lay.setSpacing(10)

        self.lbl_bulut_durum = QLabel("Durum kontrol ediliyor...")
        self.lbl_bulut_durum.setWordWrap(True)
        b_lay.addWidget(self.lbl_bulut_durum)

        form = QFormLayout()
        form.setSpacing(8)
        self.txt_email = QLineEdit()
        self.txt_email.setPlaceholderText("ornek@eposta.com")
        self.txt_sifre = QLineEdit()
        self.txt_sifre.setEchoMode(QLineEdit.Password)
        self.txt_sifre.setPlaceholderText("Şifreniz")
        self.txt_davet = QLineEdit()
        self.txt_davet.setPlaceholderText("Sadece yeni kayıtta (varsa)")

        form.addRow("E-posta:", self.txt_email)
        form.addRow("Şifre:", self.txt_sifre)
        form.addRow("Davet Kodu:", self.txt_davet)
        b_lay.addLayout(form)

        auth_row = QHBoxLayout()
        self.btn_giris = QPushButton("Giriş Yap")
        self.btn_giris.setObjectName("AnaButon")
        self.btn_giris.clicked.connect(self._bulut_giris)

        self.btn_kayit = QPushButton("Kayıt Ol")
        self.btn_kayit.clicked.connect(self._bulut_kayit)

        self.btn_cikis = QPushButton("Çıkış Yap")
        self.btn_cikis.clicked.connect(self._bulut_cikis)

        auth_row.addWidget(self.btn_giris)
        auth_row.addWidget(self.btn_kayit)
        auth_row.addWidget(self.btn_cikis)
        b_lay.addLayout(auth_row)

        sync_row = QHBoxLayout()
        self.btn_push = QPushButton("Buluta Gönder (Yedekle)")
        self.btn_push.clicked.connect(lambda: self._bulut_gonder_baslat(sessiz=False))

        self.btn_pull = QPushButton("Buluttan Çek (Eşitle)")
        self.btn_pull.clicked.connect(self._buluttan_cek_baslat)

        sync_row.addWidget(self.btn_push)
        sync_row.addWidget(self.btn_pull)
        b_lay.addLayout(sync_row)

        self.chk_oto_esitle = QCheckBox("İşlem veya not kaydedildiğinde otomatik olarak buluta gönder")
        self.chk_oto_esitle.setChecked(bool(self.veri.get("otomatik_esitle", False)))
        self.chk_oto_esitle.toggled.connect(self._oto_esitle_degisti)
        b_lay.addWidget(self.chk_oto_esitle)

        self.lbl_son_sync = QLabel(f"Son Bulut Eşitleme: {self.veri.get('son_bulut_esitleme', '-')}")
        self.lbl_son_sync.setObjectName("Soluk")
        b_lay.addWidget(self.lbl_son_sync)
        b_lay.addStretch()

        ana.addWidget(grp_yerel, 1)
        ana.addWidget(grp_bulut, 1)
        return tab

    def _kart_olustur(self, layout, baslik_metni):
        frame = QFrame()
        frame.setObjectName("Kart")
        v = QVBoxLayout(frame)
        v.setContentsMargins(6, 4, 6, 4)
        v.setSpacing(5)

        b = QLabel(baslik_metni)
        b.setFont(QFont("Segoe UI", 8, QFont.Bold))
        b.setObjectName("Soluk")
        b.setWordWrap(True)

        d = QLabel("0,00 TL")
        d.setFont(QFont("Segoe UI", 13, QFont.Bold))
        d.setObjectName("KartDeger")

        v.addWidget(b)
        v.addWidget(d)
        layout.addWidget(frame)
        return d

    def _tablo_olustur(self, basliklar):
        t = QTableWidget(0, len(basliklar))
        t.setHorizontalHeaderLabels(basliklar)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        t.horizontalHeader().setMinimumHeight(44)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(30)
        return t

    def _banka_kuru_hesapla(self, banka_adi, kod):
        spot = float(self.veri["spot_kurlar"].get(kod, 0.0))
        anahtar = f"{banka_adi}|{kod}"
        manuel = self.veri.get("manuel_banka_kurlari", {}).get(anahtar)
        if manuel:
            return spot, float(manuel["alis"]), float(manuel["satis"]), True

        if spot <= 0:
            return 0.0, 0.0, 0.0, False

        b_ayar = self.veri["bankalar"].get(banka_adi, {"alis_makas": 0.6, "satis_makas": 0.6})
        alis = spot * (1.0 - float(b_ayar["alis_makas"]) / 100.0)
        satis = spot * (1.0 + float(b_ayar["satis_makas"]) / 100.0)
        return spot, alis, satis, False

    def kurlari_guncelle(self):
        if self.kur_thread and self.kur_thread.isRunning():
            return
        self.btn_yenile.setEnabled(False)
        self.lbl_durum.setText("Kurlar güncelleniyor...")
        self.kur_thread = KurCekmeThread(self)
        self.kur_thread.bitti.connect(self._kurlar_geldi)
        self.kur_thread.hata.connect(self._kur_hatasi)
        self.kur_thread.start()

    def _kurlar_geldi(self, kurlar, zaman):
        self.veri["spot_kurlar"].update(kurlar)
        self.veri["son_guncelleme"] = zaman
        self._veri_kaydet()
        self.btn_yenile.setEnabled(True)
        self._ekrani_guncelle()
        self._varsayilan_kuru_doldur()
        self._alarmlari_kontrol_et()

    def _kur_hatasi(self, mesaj):
        self.btn_yenile.setEnabled(True)
        self.lbl_durum.setText(mesaj)

    def _alarmlari_kontrol_et(self):
        aktif_banka = self.cmb_aktif_banka.currentText()
        tetiklenenler = []
        onceki = set(self.tetiklenen_alarmlar)
        for kod, alarm in self.veri.get("alarmlar", {}).items():
            banka = alarm.get("banka") or aktif_banka
            _, alis, satis, _ = self._banka_kuru_hesapla(banka, kod)
            dec = VARLIKLAR.get(kod, {}).get("ondalik", 4)
            alt = float(alarm.get("alt", 0.0))
            ust = float(alarm.get("ust", 0.0))
            alt_anahtar = f"{kod}|{banka}|ALT|{alt}"
            ust_anahtar = f"{kod}|{banka}|UST|{ust}"
            if alt > 0 and satis > 0 and satis <= alt:
                if alt_anahtar not in self.tetiklenen_alarmlar:
                    self.tetiklenen_alarmlar.add(alt_anahtar)
                    tetiklenenler.append(f"• {kod} ALIM FIRSATI ({banka} Satış: {tr_fmt(satis, dec)} <= {tr_fmt(alt, dec)})")
            else:
                self.tetiklenen_alarmlar.discard(alt_anahtar)
            if ust > 0 and alis > 0 and alis >= ust:
                if ust_anahtar not in self.tetiklenen_alarmlar:
                    self.tetiklenen_alarmlar.add(ust_anahtar)
                    tetiklenenler.append(f"• {kod} SATIŞ FIRSATI ({banka} Alış: {tr_fmt(alis, dec)} >= {tr_fmt(ust, dec)})")
            else:
                self.tetiklenen_alarmlar.discard(ust_anahtar)

        if self.tetiklenen_alarmlar != onceki:
            self._alarm_durum_kaydet()
        if tetiklenenler:
            QApplication.beep()
            QMessageBox.information(self, "Hedef Kur Alarmı Tetiklendi", "\n".join(tetiklenenler))

    def _kur_satir_cift_tikla(self, satir, _sutun):
        kod_item = self.tbl_kurlar.item(satir, 0)
        if not kod_item:
            return
        kod = kod_item.text()
        banka = self.cmb_aktif_banka.currentText()
        spot, alis, satis, manuel_mi = self._banka_kuru_hesapla(banka, kod)
        alarm = self.veri.get("alarmlar", {}).get(kod, {})

        dlg = KurVeAlarmDialog(banka, kod, spot, alis, satis, manuel_mi, alarm, self)
        if dlg.exec_() == QDialog.Accepted:
            anahtar = f"{banka}|{kod}"
            if dlg.chk_manuel.isChecked():
                self.veri["manuel_banka_kurlari"][anahtar] = {
                    "alis": round(dlg.spn_alis.value(), 6),
                    "satis": round(dlg.spn_satis.value(), 6),
                }
            else:
                self.veri["manuel_banka_kurlari"].pop(anahtar, None)

            alt = round(dlg.spn_alt.value(), 6)
            ust = round(dlg.spn_ust.value(), 6)
            self.tetiklenen_alarmlar = {x for x in self.tetiklenen_alarmlar if not x.startswith(f"{kod}|")}
            self._alarm_durum_kaydet()
            if alt > 0 or ust > 0:
                self.veri["alarmlar"][kod] = {"alt": alt, "ust": ust, "banka": banka}
            else:
                self.veri["alarmlar"].pop(kod, None)

            self._veri_kaydet(buluta_it=True)
            self._ekrani_guncelle()
            self._varsayilan_kuru_doldur()
            self._alarmlari_kontrol_et()

    def _varsayilan_kuru_doldur(self):
        banka = self.cmb_islem_banka.currentText()
        kod = self.cmb_islem_varlik.currentData()
        if not kod:
            return
        _, alis, satis, _ = self._banka_kuru_hesapla(banka, kod)
        hedef = satis if self.cmb_islem_tip.currentText() == "ALIŞ" else alis
        if hedef > 0:
            self.spn_kur.setValue(hedef)

    def _banka_combobox_yenile(self):
        sirali = bankalari_sirala(self.veri["bankalar"])
        for cmb in [self.cmb_aktif_banka, self.cmb_islem_banka]:
            sec = cmb.currentText()
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItems(sirali)
            if sec in self.veri["bankalar"]:
                cmb.setCurrentText(sec)
            cmb.blockSignals(False)

    def _banka_ayarlari_ac(self):
        dlg = BankaAyarDialog(self.veri["bankalar"], self.cmb_aktif_banka.currentText(), self)
        if dlg.exec_() == QDialog.Accepted:
            self.veri["bankalar"] = {ad: dlg.bankalar[ad] for ad in bankalari_sirala(dlg.bankalar)}
            self._veri_kaydet(buluta_it=True)
            self._banka_combobox_yenile()
            self._ekrani_guncelle()

    def _islem_kaydet(self):
        tip = self.cmb_islem_tip.currentText()
        banka = self.cmb_islem_banka.currentText()
        kod = self.cmb_islem_varlik.currentData()
        miktar = self.spn_miktar.value()
        kur = self.spn_kur.value()
        islem_not = self.txt_islem_not.text().strip()[:ISLEM_NOT_MAX]

        if miktar <= 0 or kur <= 0:
            QMessageBox.warning(self, "Eksik Bilgi", "Miktar ve kur 0'dan büyük olmalıdır.")
            return

        ham_tutar = miktar * kur
        bsmv = ham_tutar * 0.002 if (tip == "ALIŞ" and self.chk_bsmv.isChecked()) else 0.0
        toplam = ham_tutar + bsmv if tip == "ALIŞ" else ham_tutar

        secilen = self.dt_islem.date()
        saat = datetime.now().strftime("%H:%M") if secilen == QDate.currentDate() else "12:00"
        tarih = f"{secilen.toString('yyyy-MM-dd')} {saat}"

        kayit = {
            "id": str(uuid.uuid4())[:8],
            "tarih": tarih,
            "tip": tip,
            "banka": banka,
            "kod": kod,
            "miktar": round(miktar, 6),
            "kur": round(kur, 6),
            "bsmv": round(bsmv, 2),
            "toplam": round(toplam, 2),
            "not": islem_not,
        }

        if tip == "SATIŞ":
            _, _, onceki_uyari = portfoy_hesapla(self.veri["islemler"])
            _, _, yeni_uyari = portfoy_hesapla(self.veri["islemler"] + [kayit])
            if len(yeni_uyari) > len(onceki_uyari):
                QMessageBox.warning(
                    self, "Yetersiz Varlık",
                    f"{banka} hesabında {secilen.toString('dd.MM.yyyy')} tarihinde bu satış için yeterli {kod} yok "
                    "(veya bu satış sonraki satışları bozuyor).\n\n" + yeni_uyari[-1]
                )
                return

        self.veri["islemler"].append(kayit)
        self.txt_islem_not.clear()
        self._veri_kaydet(buluta_it=True)
        self._ekrani_guncelle()

    def _secili_islem_id(self, satir=None):
        if satir is None or isinstance(satir, bool):
            satir = self.tbl_islemler.currentRow()
        if satir is None or satir < 0:
            return None
        item = self.tbl_islemler.item(satir, 0)
        return item.data(Qt.UserRole) if item else None

    def _islem_bul(self, islem_id):
        return next((i for i in self.veri["islemler"] if i.get("id") == islem_id), None)

    def _islem_notu_duzenle(self, satir=None, _sutun=None):
        isl = self._islem_bul(self._secili_islem_id(satir))
        if not isl:
            QMessageBox.information(self, "Seçim Gerekli", "Notunu düzenlemek için bir işlem satırı seçin.")
            return
        mevcut = str(isl.get("not", ""))
        yeni_not, ok = QInputDialog.getText(
            self,
            "İşlem Notunu Düzenle",
            f"{isl['tarih']} — {isl['banka']} {isl['kod']} ({isl['tip']}) notu (maks. {ISLEM_NOT_MAX} karakter):",
            QLineEdit.Normal,
            mevcut
        )
        if ok:
            isl["not"] = yeni_not.strip()[:ISLEM_NOT_MAX]
            self._veri_kaydet(buluta_it=True)
            self._ekrani_guncelle()

    def _secili_islemi_sil(self):
        isl = self._islem_bul(self._secili_islem_id())
        if not isl:
            QMessageBox.information(self, "Seçim Gerekli", "Silmek için bir işlem satırı seçin.")
            return
        kalan = [i for i in self.veri["islemler"] if i is not isl]
        _, _, once = portfoy_hesapla(self.veri["islemler"])
        _, _, sonra = portfoy_hesapla(kalan)
        ek = ""
        if len(sonra) > len(once):
            ek = "\n\n⚠ DİKKAT: Bu kaydın silinmesi tutarsızlık oluşturacak:\n" + sonra[-1]
        dec = VARLIKLAR.get(isl["kod"], {}).get("ondalik", 4)
        cevap = QMessageBox.question(
            self, "İşlem Silme Onayı",
            f"{isl['tarih']} — {isl['banka']} {isl['kod']} {isl['tip']} "
            f"{tr_fmt(isl['miktar'], 4)} x {tr_fmt(isl['kur'], dec)} TL\n\nBu işlem silinsin mi?{ek}",
            QMessageBox.Yes | QMessageBox.No
        )
        if cevap != QMessageBox.Yes:
            return
        self.veri["islemler"] = kalan
        self._veri_kaydet(buluta_it=True)
        self._ekrani_guncelle()

    # --- Yerel Yedekleme İşlemleri ---
    def _json_yedek_al(self):
        varsayilan = f"dodni_yatirim_yedek_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
        yol, _ = QFileDialog.getSaveFileName(self, "JSON Yedek Kaydet", varsayilan, "JSON Dosyası (*.json)")
        if not yol:
            return
        try:
            with open(yol, "w", encoding="utf-8") as f:
                json.dump(self.veri, f, ensure_ascii=False, indent=2)
            QMessageBox.information(self, "Yedek Alındı", f"Yedek başarıyla kaydedildi:\n{yol}")
        except Exception as e:
            QMessageBox.critical(self, "Yedekleme Hatası", str(e))

    def _zip_yedek_al(self):
        varsayilan = f"dodni_yatirim_yedek_{datetime.now().strftime('%Y%m%d_%H%M')}.zip"
        yol, _ = QFileDialog.getSaveFileName(self, "ZIP Yedek Kaydet", varsayilan, "ZIP Arşivi (*.zip)")
        if not yol:
            return
        try:
            self._veri_kaydet()
            with zipfile.ZipFile(yol, "w", zipfile.ZIP_DEFLATED) as zf:
                if os.path.exists(DATA_FILE):
                    zf.write(DATA_FILE, arcname="yatirim_data.json")
            QMessageBox.information(self, "ZIP Yedek Alındı", f"Yedek arşivi oluşturuldu:\n{yol}")
        except Exception as e:
            QMessageBox.critical(self, "ZIP Hatası", str(e))

    def _yedekten_geri_yukle(self):
        yol, _ = QFileDialog.getOpenFileName(
            self, "Yedek Dosyası Seç", "", "Yedek Dosyaları (*.json *.zip)"
        )
        if not yol:
            return
        cevap = QMessageBox.question(
            self, "Geri Yükleme Onayı",
            "Mevcut veriler seçtiğiniz yedek dosyasıyla değiştirilecek. Devam etmek istiyor musunuz?",
            QMessageBox.Yes | QMessageBox.No
        )
        if cevap != QMessageBox.Yes:
            return
        try:
            if yol.lower().endswith(".zip"):
                with zipfile.ZipFile(yol, "r") as zf:
                    hedef = next((n for n in zf.namelist() if n.endswith(".json")), None)
                    if not hedef:
                        raise ValueError("ZIP içinde geçerli JSON veri dosyası bulunamadı.")
                    yuklenen = json.loads(zf.read(hedef).decode("utf-8"))
            else:
                with open(yol, "r", encoding="utf-8") as f:
                    yuklenen = json.load(f)

            if not isinstance(yuklenen, dict) or "islemler" not in yuklenen:
                raise ValueError("Seçilen dosya geçerli bir DODNI Yatırım yedeği değil.")

            baz = self._varsayilan_veri()
            baz.update(yuklenen)
            self.veri = self._bankalari_birlestir(baz)
            self._yeni_not_hazirla()
            self._veri_kaydet(buluta_it=True)
            self._banka_combobox_yenile()
            self._ekrani_guncelle()
            QMessageBox.information(self, "Başarılı", "Yedek başarıyla geri yüklendi.")
        except Exception as e:
            QMessageBox.critical(self, "Geri Yükleme Hatası", str(e))

    def _veri_klasorunu_ac(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(DATA_DIR))

    # --- Supabase Bulut İşlemleri ---
    def _bulut_durum_guncelle(self):
        hazir = self.sb.yapilandirildi_mi()
        girisli = self.sb.giris_yapildi_mi()

        c = self._renk()
        if not hazir:
            self.lbl_bulut_durum.setText(
                "Durum: Supabase anahtarları henüz girilmedi. 2. Supabase projenizi oluşturup "
                "dodni_yatirim.py üst kısmındaki SUPABASE_URL ve SUPABASE_ANON_KEY satırlarını doldurun."
            )
            self.lbl_bulut_durum.setStyleSheet(f"color: {c['amber']};")
        elif girisli:
            self.lbl_bulut_durum.setText(f"Bağlı Hesap: {self.sb.session.get('email', '-')}")
            self.lbl_bulut_durum.setStyleSheet(f"color: {c['green']}; font-weight: bold;")
        else:
            self.lbl_bulut_durum.setText("Durum: Supabase hazır — giriş yapılmadı (çevrimdışı mod).")
            self.lbl_bulut_durum.setStyleSheet(f"color: {c['muted']};")

        self.btn_giris.setEnabled(hazir and not girisli)
        self.btn_kayit.setEnabled(hazir and not girisli)
        self.btn_cikis.setEnabled(girisli)
        self.btn_push.setEnabled(hazir and girisli)
        self.btn_pull.setEnabled(hazir and girisli)
        self.lbl_son_sync.setText(f"Son Bulut Eşitleme: {self.veri.get('son_bulut_esitleme', '-')}")

    def _bulut_islem_baslat(self, islem, payload=None, sessiz=False):
        if self.bulut_thread and self.bulut_thread.isRunning():
            if islem in ("push", "pull"):
                if islem == "pull" or not (self._bekleyen_bulut and self._bekleyen_bulut[0] == "pull"):
                    onceki_sessiz = self._bekleyen_bulut[1] if self._bekleyen_bulut else True
                    self._bekleyen_bulut = (islem, sessiz if islem == "pull" else (sessiz and onceki_sessiz))
            else:
                QMessageBox.information(self, "Bulut", "Devam eden bir bulut işlemi var, lütfen birkaç saniye bekleyin.")
            return
        self._bulut_sessiz = sessiz
        self.bulut_thread = BulutIslemThread(self.sb, islem, payload, self)
        self.bulut_thread.bitti.connect(self._bulut_islem_bitti)
        self.bulut_thread.hata.connect(self._bulut_islem_hatasi)
        self.bulut_thread.finished.connect(self._bulut_thread_bitti)
        self.bulut_thread.start()

    def _bulut_thread_bitti(self):
        bekleyen = self._bekleyen_bulut
        self._bekleyen_bulut = None
        if not bekleyen or not self.sb.giris_yapildi_mi():
            return
        islem, sessiz = bekleyen
        if islem == "pull":
            self._buluttan_cek_baslat(sessiz=sessiz)
        else:
            self._bulut_gonder_baslat(sessiz=sessiz)

    def _bulut_giris(self):
        email = self.txt_email.text().strip()
        sifre = self.txt_sifre.text()
        if not email or not sifre:
            QMessageBox.warning(self, "Eksik Bilgi", "Lütfen e-posta ve şifrenizi girin.")
            return
        self._bulut_islem_baslat("giris", {"email": email, "password": sifre})

    def _bulut_kayit(self):
        email = self.txt_email.text().strip()
        sifre = self.txt_sifre.text()
        if not email or len(sifre) < 6:
            QMessageBox.warning(self, "Eksik Bilgi", "Geçerli bir e-posta ve en az 6 karakterli şifre girin.")
            return
        self._bulut_islem_baslat("kayit", {
            "email": email, "password": sifre, "davet_kodu": self.txt_davet.text().strip()
        })

    def _bulut_cikis(self):
        self._bekleyen_bulut = None
        self.sb.cikis_yap()
        self._bulut_durum_guncelle()

    def _bulut_gonder_baslat(self, sessiz=False):
        payload = json.loads(json.dumps(self.veri))
        self._bulut_islem_baslat("push", {"veri": payload}, sessiz=sessiz)

    def _buluttan_cek_baslat(self, sessiz=False):
        self._bulut_islem_baslat("pull", sessiz=sessiz)

    def _oto_esitle_degisti(self, durum):
        self.veri["otomatik_esitle"] = bool(durum)
        self._veri_kaydet()

    def _bulut_islem_bitti(self, islem, sonuc):
        sessiz = getattr(self, "_bulut_sessiz", False)
        if islem == "giris":
            self.txt_sifre.clear()
            self._bulut_durum_guncelle()
            QMessageBox.information(self, "Giriş Başarılı", f"Hoş geldiniz: {sonuc}\n\nBulut verileriniz kontrol ediliyor...")
            self._bekleyen_bulut = ("pull", False)
        elif islem == "kayit":
            self.txt_sifre.clear()
            self._bulut_durum_guncelle()
            QMessageBox.information(self, "Kayıt Başarılı", f"Hesap oluşturuldu: {sonuc}")
            if self.sb.giris_yapildi_mi():
                self._bekleyen_bulut = ("pull", False)
        elif islem == "push":
            self.veri["son_bulut_esitleme"] = sonuc
            self._veri_kaydet()
            self._bulut_durum_guncelle()
            if not sessiz:
                QMessageBox.information(self, "Buluta Gönderildi", f"Veriler bulutla eşitlendi ({sonuc}).")
        elif islem == "pull":
            self._bulut_verisini_isle(sonuc, sessiz)

    def _bulut_verisini_isle(self, kayit, sessiz):
        bulut = kayit.get("data") if isinstance(kayit, dict) else None
        if not isinstance(bulut, dict):
            if not veri_bos_mu(self.veri):
                self._bekleyen_bulut = ("push", sessiz)
                if not sessiz:
                    QMessageBox.information(self, "Bilgi", "Bulutta kayıtlı veri yok; bu cihazdaki veriler buluta yüklenecek.")
            elif not sessiz:
                QMessageBox.information(self, "Bilgi", "Bulutta henüz kayıtlı veri bulunamadı.")
            return

        bulut_zaman = "-"
        try:
            dt = datetime.fromisoformat(str(kayit.get("updated_at", "")).replace("Z", "+00:00"))
            bulut_zaman = dt.astimezone().strftime("%d.%m.%Y %H:%M")
        except Exception:
            pass

        if veri_imzasi(bulut) == veri_imzasi(self.veri):
            self.veri["son_bulut_esitleme"] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            self._veri_kaydet()
            self._bulut_durum_guncelle()
            if not sessiz:
                QMessageBox.information(self, "Güncel", f"Bulut ve bu cihazdaki veriler zaten aynı (son bulut kaydı: {bulut_zaman}).")
            return

        if veri_bos_mu(bulut) and not veri_bos_mu(self.veri):
            self._bekleyen_bulut = ("push", sessiz)
            return

        if not veri_bos_mu(self.veri):
            cevap = QMessageBox.question(
                self, "Bulut Verisi Farklı",
                "Bulut hesabınızda bu cihazdakinden farklı bir portföy kaydı bulundu.\n"
                f"Son bulut güncellemesi: {bulut_zaman}\n\n"
                f"Bulut: {len(bulut.get('islemler') or [])} işlem, {len(bulut.get('notlar') or [])} not\n"
                f"Bu cihaz: {len(self.veri.get('islemler') or [])} işlem, {len(self.veri.get('notlar') or [])} not\n\n"
                "• Evet: Buluttaki verileri bu cihaza indir (bu cihazdakiler silinir)\n"
                "• Hayır: Bu cihazdaki verileri koru ve buluta yaz",
                QMessageBox.Yes | QMessageBox.No
            )
            if cevap != QMessageBox.Yes:
                self._bekleyen_bulut = ("push", False)
                return

        baz = self._varsayilan_veri()
        baz.update(bulut)
        # Cihaza özgü alanlar korunur
        for alan in CIHAZA_OZEL_ALANLAR:
            if alan == "spot_kurlar" and not self.veri.get("spot_kurlar"):
                continue
            baz[alan] = self.veri.get(alan, baz.get(alan))
        baz["son_bulut_esitleme"] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        self.veri = self._bankalari_birlestir(baz)
        self._yeni_not_hazirla()
        self._veri_kaydet()
        self._banka_combobox_yenile()
        self._bulut_durum_guncelle()
        self._ekrani_guncelle()
        QMessageBox.information(self, "Buluttan Çekildi", f"Buluttaki veriler ({bulut_zaman}) bu cihaza aktarıldı.")

    def _bulut_islem_hatasi(self, islem, hata_mesaji):
        self._bulut_durum_guncelle()
        if not getattr(self, "_bulut_sessiz", False):
            if islem == "kayit" and ("Database error" in hata_mesaji or "davet" in hata_mesaji.lower()):
                hata_mesaji = "Davet kodu geçersiz, pasif veya kullanım limiti dolmuş."
            QMessageBox.warning(self, f"Bulut Hatası ({islem})", hata_mesaji)
        else:
            self.lbl_durum.setText(f"Bulut uyarısı: {hata_mesaji[:90]}")

    # --- Hesaplama ve Ekran Güncelleme ---
    def _pozisyonlari_hesapla(self):
        acik, _, _ = portfoy_hesapla(self.veri["islemler"])
        return acik

    def _ekrani_guncelle(self):
        tema_c = self._renk()
        self.lbl_durum.setText(f"Son Güncelleme: {self.veri.get('son_guncelleme', '-')}")
        aktif_banka = self.cmb_aktif_banka.currentText()

        # 1. Canlı Kur Tablosu
        self.tbl_kurlar.setRowCount(0)
        for kod, bilgi in VARLIKLAR.items():
            spot, alis, satis, manuel_mi = self._banka_kuru_hesapla(aktif_banka, kod)
            makas_tl = satis - alis
            baz_fiyat = spot if spot > 0 else alis
            makas_yuzde = ((satis - alis) / baz_fiyat * 100.0) if baz_fiyat > 0 else 0.0
            dec = bilgi["ondalik"]

            alarm = self.veri.get("alarmlar", {}).get(kod, {})
            alt = float(alarm.get("alt", 0.0))
            ust = float(alarm.get("ust", 0.0))
            alarm_banka = alarm.get("banka") or aktif_banka
            if alarm_banka != aktif_banka and (alt > 0 or ust > 0):
                _, a_alis, a_satis, _ = self._banka_kuru_hesapla(alarm_banka, kod)
            else:
                a_alis, a_satis = alis, satis
            parcalar = []
            durum_renk = tema_c["muted"]

            if manuel_mi:
                parcalar.append("Sabit Kur")
                durum_renk = tema_c["amber"]
            if alarm_banka != aktif_banka and (alt > 0 or ust > 0):
                parcalar.append(f"[{alarm_banka}]")
            if alt > 0:
                if a_satis > 0 and a_satis <= alt:
                    parcalar.append(f"AL <= {tr_fmt(alt, dec)}")
                    durum_renk = tema_c["green"]
                else:
                    parcalar.append(f"Alt: {tr_fmt(alt, dec)}")
            if ust > 0:
                if a_alis > 0 and a_alis >= ust:
                    parcalar.append(f"SAT >= {tr_fmt(ust, dec)}")
                    durum_renk = tema_c["red"]
                else:
                    parcalar.append(f"Üst: {tr_fmt(ust, dec)}")

            durum_metin = " | ".join(parcalar) if parcalar else "-"

            r = self.tbl_kurlar.rowCount()
            self.tbl_kurlar.insertRow(r)
            degerler = [
                kod, bilgi["ad"], bilgi["tur"],
                tr_fmt(spot, dec), tr_fmt(alis, dec), tr_fmt(satis, dec),
                tr_fmt(makas_tl, dec), f"%{tr_fmt(makas_yuzde, 2)}", durum_metin
            ]
            for c, metin in enumerate(degerler):
                item = QTableWidgetItem(metin)
                if 3 <= c <= 7:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                elif c in (0, 2, 8):
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 0:
                    item.setForeground(QColor(tema_c["amber"] if bilgi["tur"] == "Maden" else tema_c["accent"]))
                elif c in (4, 5) and manuel_mi:
                    item.setForeground(QColor(tema_c["amber"]))
                elif c == 8:
                    item.setForeground(QColor(durum_renk))
                self.tbl_kurlar.setItem(r, c, item)

        # 2. Portföy Tablosu ve Özet Kartları
        pozisyonlar, realize_haritasi, veri_uyarilari = portfoy_hesapla(self.veri["islemler"])
        self.tbl_portfoy.setRowCount(0)

        toplam_banka_deger = 0.0
        toplam_spot_deger = 0.0
        toplam_maliyet = 0.0

        sirali_poz = sorted(pozisyonlar.items(), key=lambda x: (tr_sirala_anahtar(x[0][0]), x[0][1]))
        for (banka, kod), p in sirali_poz:
            miktar = p["miktar"]
            maliyet = p["maliyet"]
            ort_maliyet = maliyet / miktar if miktar > 0 else 0.0
            spot, banka_alis, _, _ = self._banka_kuru_hesapla(banka, kod)

            bozdurma_degeri = miktar * banka_alis
            spot_degeri = miktar * spot
            kz_tl = bozdurma_degeri - maliyet
            kz_yuzde = (kz_tl / maliyet * 100.0) if maliyet > 0 else 0.0

            toplam_banka_deger += bozdurma_degeri
            toplam_spot_deger += spot_degeri
            toplam_maliyet += maliyet

            dec = VARLIKLAR.get(kod, {}).get("ondalik", 4)
            r = self.tbl_portfoy.rowCount()
            self.tbl_portfoy.insertRow(r)
            satir = [
                banka, kod, tr_fmt(miktar, 4), tr_fmt(ort_maliyet, dec),
                tr_fmt(banka_alis, dec), tr_fmt(maliyet, 2),
                tr_fmt(bozdurma_degeri, 2), tr_fmt(kz_tl, 2), f"%{tr_fmt(kz_yuzde, 2)}"
            ]
            for c, metin in enumerate(satir):
                item = QTableWidgetItem(metin)
                if c >= 2:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                elif c == 1:
                    item.setTextAlignment(Qt.AlignCenter)
                    item.setForeground(QColor(tema_c["amber"] if VARLIKLAR.get(kod, {}).get("tur") == "Maden" else tema_c["accent"]))
                if c in (7, 8):
                    item.setForeground(QColor(tema_c["green"] if kz_tl >= 0 else tema_c["red"]))
                self.tbl_portfoy.setItem(r, c, item)

        net_kz = toplam_banka_deger - toplam_maliyet
        net_kz_yuzde = (net_kz / toplam_maliyet * 100.0) if toplam_maliyet > 0 else 0.0
        makas_maliyeti = max(0.0, toplam_spot_deger - toplam_banka_deger)

        self.lbl_toplam_banka.setText(f"{tr_fmt(toplam_banka_deger)} TL")
        self.lbl_toplam_spot.setText(f"{tr_fmt(toplam_spot_deger)} TL")
        self.lbl_toplam_maliyet.setText(f"{tr_fmt(toplam_maliyet)} TL")
        self.lbl_net_kz.setText(f"{tr_fmt(net_kz)} TL (%{tr_fmt(net_kz_yuzde)})")
        self.lbl_net_kz.setStyleSheet(f"color: {tema_c['green'] if net_kz >= 0 else tema_c['red']};")
        self.lbl_makas_fark.setText(f"-{tr_fmt(makas_maliyeti)} TL")
        self.lbl_makas_fark.setStyleSheet(f"color: {tema_c['amber']};")

        toplam_realize = sum(realize_haritasi.values())
        self.lbl_realize.setText(f"{tr_fmt(toplam_realize)} TL")
        self.lbl_realize.setStyleSheet(f"color: {tema_c['green'] if toplam_realize >= 0 else tema_c['red']};")
        self.lbl_realize.setToolTip("Satışlardan elde edilen kesinleşmiş kâr/zarar (satış kuru - ortalama maliyet)")
        if veri_uyarilari:
            self.lbl_durum.setText(f"Veri uyarısı: {veri_uyarilari[-1][:110]}")

        # 3. İşlem Geçmişi (tarihe göre yeniden eskiye)
        self.tbl_islemler.setRowCount(0)
        for isl in reversed(kronolojik(self.veri["islemler"])):
            dec = VARLIKLAR.get(isl["kod"], {}).get("ondalik", 4)
            not_metni = str(isl.get("not", "")).strip()
            realize = realize_haritasi.get(isl.get("id")) if isl["tip"] == "SATIŞ" else None
            r = self.tbl_islemler.rowCount()
            self.tbl_islemler.insertRow(r)
            satir = [
                isl["tarih"], isl["tip"], isl["banka"], isl["kod"],
                tr_fmt(isl["miktar"], 4), tr_fmt(isl["kur"], dec),
                tr_fmt(isl["bsmv"], 2), tr_fmt(isl["toplam"], 2),
                tr_fmt(realize, 2) if realize is not None else "-",
                not_metni if not_metni else "-"
            ]
            for c, metin in enumerate(satir):
                item = QTableWidgetItem(metin)
                if c == 0:
                    item.setData(Qt.UserRole, isl.get("id"))
                if 4 <= c <= 8:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                elif c in (0, 1, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                elif c == 9:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    if not_metni:
                        item.setToolTip(not_metni)
                        item.setForeground(QColor(tema_c["text"]))
                    else:
                        item.setForeground(QColor(tema_c["muted2"]))
                if c == 1:
                    item.setForeground(QColor(tema_c["green"] if isl["tip"] == "ALIŞ" else tema_c["red"]))
                if c == 8 and realize is not None:
                    item.setForeground(QColor(tema_c["green"] if realize >= 0 else tema_c["red"]))
                self.tbl_islemler.setItem(r, c, item)

        # 4. Not Listesi
        self._not_listesini_yenile()

    def calisan_thread_var(self):
        return any(t is not None and t.isRunning() for t in (self.kur_thread, self.bulut_thread))

    def closeEvent(self, event):
        self.oto_timer.stop()
        if self.kur_thread and self.kur_thread.isRunning():
            self.kur_thread.durdur()
            self.kur_thread.wait(2000)
        if self.bulut_thread and self.bulut_thread.isRunning():
            self.bulut_thread.wait(3000)
        event.accept()


if __name__ == "__main__":
    hata_yakalayici_kur()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    try:
        pencere = DodniYatirimApp()
        pencere.show()
    except Exception:
        QMessageBox.critical(None, "Başlatma Hatası", traceback.format_exc())
        sys.exit(1)
    kod = app.exec_()
    if pencere.calisan_thread_var():
        # Askıda kalan ağ isteği varsa çökmeyi önlemek için doğrudan çık (veri yazımları atomik)
        os._exit(kod)
    sys.exit(kod)