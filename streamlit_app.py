"""Neler yaptık: günlük yapılacaklar listesi (Streamlit).

Bu depoda yalnızca kod var. İşler, GITHUB_DEPO ile verilen ayrı ve gizli bir deponun "veri"
dalındaki isler.json dosyasında durur; dal yoksa main'deki isler.json ile oluşur.
Gereken Secrets: YONETICI_SIFRESI, GITHUB_TOKEN, GITHUB_DEPO
"""
import base64
import hmac
import json
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
import streamlit as st

DAL, DOSYA = "veri", "isler.json"
TZ = ZoneInfo("Europe/Istanbul")
AYLAR = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()
GUNLER = "Pazartesi Salı Çarşamba Perşembe Cuma Cumartesi Pazar".split()


def gizli(ad):
    try:
        return str(st.secrets.get(ad, ""))
    except Exception:  # Secrets hiç girilmemiş
        return ""


SIFRE, JETON, DEPO = gizli("YONETICI_SIFRESI"), gizli("GITHUB_TOKEN"), gizli("GITHUB_DEPO")


# ---------- Veri ----------
# Streamlit betiği her tıklamada yeniden çalıştırır; burada sınıf tanımlansa önbellekteki
# Depo'nun hatası yakalanamazdı. Bu yüzden yerleşik bir tür kullanılıyor.
KayitHatasi = RuntimeError


def gh(yontem, yol, **k):
    try:
        return requests.request(yontem, f"https://api.github.com/repos/{DEPO}{yol}", timeout=20,
                                headers={"Authorization": f"Bearer {JETON}", "Accept": "application/vnd.github+json"}, **k)
    except requests.RequestException as e:
        raise KayitHatasi("GitHub'a ulaşılamadı. Biraz sonra tekrar dene.") from e


class Depo:
    """Listenin bellekteki kopyası. Her değişiklik önce GitHub'a yazılır, sonra burada görünür."""

    def __init__(self):
        self.kilit = threading.Lock()
        self.isler, self.sha, self.okundu = [], None, 0.0

    def _dal_ac(self):
        """Kayıt dalı hiç yoksa main'den açar. Dal varsa dokunmaz."""
        if gh("GET", f"/git/ref/heads/{DAL}").status_code != 404:
            return False
        ana = gh("GET", "/git/ref/heads/main")
        if ana.status_code != 200:
            return False
        return gh("POST", "/git/refs", json={"ref": f"refs/heads/{DAL}", "sha": ana.json()["object"]["sha"]}).status_code == 201

    def _oku(self):
        r = gh("GET", f"/contents/{DOSYA}", params={"ref": DAL})
        if r.status_code == 404 and self._dal_ac():
            r = gh("GET", f"/contents/{DOSYA}", params={"ref": DAL})
        if r.status_code in (401, 403, 404):
            raise KayitHatasi("GitHub anahtarı listeye erişemiyor. Secrets kutusundaki GITHUB_TOKEN ve GITHUB_DEPO satırlarını, anahtarda da bu depo için Contents: Read and write iznini kontrol et.")
        if r.status_code != 200:
            raise KayitHatasi(f"Liste okunamadı (GitHub {r.status_code}).")
        v = r.json()
        if v.get("encoding") != "base64" or not v.get("content"):  # 1 MB üstü dosyalar ayrı okunur
            b = gh("GET", f"/git/blobs/{v['sha']}")
            if b.status_code != 200:
                raise KayitHatasi(f"Liste okunamadı (GitHub {b.status_code}).")
            v["content"] = b.json()["content"]
        self.isler, self.sha, self.okundu = json.loads(base64.b64decode(v["content"])), v["sha"], time.time()

    def liste(self):
        with self.kilit:
            if time.time() - self.okundu > 20:
                self._oku()
            return [dict(i) for i in self.isler]

    def degistir(self, islem):
        with self.kilit:
            for deneme in range(4):
                if deneme or not self.sha:
                    self._oku()
                yeni = [dict(i) for i in self.isler]
                sonuc = islem(yeni)  # None: yerinde değişti
                yeni = yeni if sonuc is None else sonuc
                if yeni == self.isler:
                    return
                r = gh("PUT", f"/contents/{DOSYA}", json={
                    "message": "Liste güncellendi", "branch": DAL, "sha": self.sha,
                    "content": base64.b64encode(json.dumps(yeni, ensure_ascii=False, indent=0).encode()).decode()})
                if r.status_code in (200, 201):
                    self.isler, self.sha, self.okundu = yeni, r.json()["content"]["sha"], time.time()
                    return
                if r.status_code not in (409, 422):  # başka yerden değişmişse yeniden oku ve dene
                    break
                time.sleep(0.4 * (deneme + 1))
            raise KayitHatasi("Son değişiklik kaydedilemedi. GitHub anahtarında Contents: Read and write izni olduğundan emin ol."
                              if r.status_code in (401, 403, 404) else f"Son değişiklik kaydedilemedi (GitHub {r.status_code}). Tekrar dene.")


@st.cache_resource
def depo():
    return Depo()


@st.cache_resource
def yanlislar():
    """Bütün ziyaretçilerin hatalı şifre zamanları."""
    return []


def degistir(islem):
    try:
        depo().degistir(islem)
        return True
    except KayitHatasi as e:
        st.session_state.hata = str(e)
        return False


def alan(id_, **yeni):
    def islem(isler):
        for i in isler:
            if i["id"] == id_:
                i.update(yeni)
    return degistir(islem)


def simdi():
    return datetime.now(TZ).isoformat()


def bugun():
    return datetime.now(TZ).date()


# ---------- İşlemler ----------
def ekle():
    metin = st.session_state.yeni.strip()
    if metin:
        yeni = {"id": uuid.uuid4().hex, "metin": metin, "gun": st.session_state.gun.isoformat(),
                "bitti": False, "eklendi": simdi(), "bitis": None, "oncelik": None}
        if not degistir(lambda isler: isler + [yeni]):
            st.session_state.hata += f" Eklenemeyen iş: {metin}"


def isaretle(id_):
    bitti = st.session_state[f"c_{id_}"]
    alan(id_, bitti=bitti, bitis=simdi() if bitti else None)


def oncelik(id_, var):
    alan(id_, **({"oncelik": None} if var else {"oncelik": simdi(), "bekle": None}))


def beklet(id_, var):
    alan(id_, **({"bekle": None} if var else {"bekle": simdi(), "oncelik": None}))


def duzenle_ac(id_):
    st.session_state.duzenlenen = id_


def duzenle_kaydet(id_):
    metin = st.session_state[f"d_{id_}"].strip()
    if not metin or alan(id_, metin=metin):
        st.session_state.duzenlenen = None


def sil(is_):
    if degistir(lambda isler: [i for i in isler if i["id"] != is_["id"]]):
        st.session_state.silinen = is_


def geri_al():
    s = st.session_state.silinen
    if degistir(lambda isler: isler if any(i["id"] == s["id"] for i in isler) else isler + [s]):
        st.session_state.silinen = None


def git(gun):
    st.session_state.gun = gun
    st.session_state.duzenlenen = None


def tasi():
    """Bitmeyen işler bitene kadar her gün yeni güne geçer; "ilk" yazıldığı günü saklar."""
    b = bugun().isoformat()

    def islem(isler):
        for i in isler:
            if not i["bitti"] and i["gun"] < b:
                i["ilk"] = i.get("ilk") or i["gun"]
                i["gun"] = b
    return degistir(islem)


def beklemede(i):
    return bool(i.get("bekle")) and not i["bitti"]


def sirala(isler):
    """Bitmemiş öncelikliler en üstte (son işaretlenen ilk), sonra diğerleri, beklemedekiler, en altta bitenler."""
    isler = sorted(isler, key=lambda i: (i["eklendi"], i["id"]))
    ust = sorted((i for i in isler if i["oncelik"] and not i["bitti"]), key=lambda i: i["oncelik"], reverse=True)
    alt = [i for i in isler if beklemede(i)]
    biten = sorted((i for i in isler if i["bitti"]), key=lambda i: i["bitis"] or "", reverse=True)
    return ust + [i for i in isler if not i["oncelik"] and not i["bitti"] and not beklemede(i)] + alt + biten


# ---------- Görünüm ----------
def duz(metin):
    """Yazılan metin Markdown olarak yorumlanmasın."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~:$<>&])", r"\\\1", metin)


st.set_page_config(page_title="Neler yaptık", page_icon=":material/checklist:")
st.html("""<style>
.stMainBlockContainer{max-width:820px;padding-top:4rem}
.stMainBlockContainer h1{font-weight:800;padding-bottom:0}
.st-key-pad{background:#fffdf2;border-radius:6px 6px 14px 14px;padding:16px 18px 20px;box-shadow:0 8px 0 -2px rgba(27,26,20,.16);gap:0}
.st-key-pad [data-testid=stForm]{border:0;padding:0 0 12px}
.st-key-pad [data-testid=stTextInputRootElement]{background:#fff;border:1px solid #cfc9ae}
[class*=st-key-satir_]{border-top:1px solid #d9e3ea;padding:6px 0;min-height:54px;flex-wrap:nowrap!important;gap:4px!important}
[class*=st-key-satir_]>div{flex-shrink:0;min-width:0!important}
[class*=st-key-satir_]>div:first-child{flex:1 1 0!important}
.st-key-pad .stProgress{margin-bottom:14px}
.stCheckbox label{align-items:center}
.stCheckbox label:not(:has(input:checked))>div:first-of-type{background:#fff;border-color:#1b1a14}
[class*=st-key-satir_] .stCheckbox label *{white-space:normal!important}
[class*=st-key-satir_] .stCheckbox label p{font-size:18px;overflow-wrap:anywhere}
[class*=st-key-satir_] .stCheckbox:has(input:checked) label p{color:#5f5a45;text-decoration:line-through #d3281c 2px}
[class*=st-key-p0_] button,[class*=st-key-p1_] button,[class*=st-key-b0_] button,[class*=st-key-b1_] button,[class*=st-key-e_] button,[class*=st-key-x_] button{min-width:40px;min-height:40px;padding:0}
[class*=st-key-satir_onemli_]{background:#ffeb99;margin:0 -10px;padding-left:10px;padding-right:10px;width:calc(100% + 20px);max-width:none}
[class*=st-key-satir_onemli_] .stCheckbox label p{font-weight:700}
[class*=st-key-p0_] button,[class*=st-key-b0_] button{color:#8a8465}
[class*=st-key-satir_bekle_]{background:#efebdc}
[class*=st-key-satir_bekle_] .stCheckbox label p{color:#5f5a45}
[class*=st-key-p1_] button{color:#d3281c}
@media(max-width:480px){[class*=st-key-p0_] button,[class*=st-key-p1_] button,[class*=st-key-b0_] button,[class*=st-key-b1_] button,[class*=st-key-e_] button,[class*=st-key-x_] button{min-width:28px}[class*=st-key-satir_]{gap:0!important}}
</style>""")

s = st.session_state
if len(SIFRE) < 10 or not JETON or not DEPO:
    st.title("Neler yaptık", anchor=False)
    st.info("Kurulum bitmedi. Streamlit'te Settings → Secrets kutusuna YONETICI_SIFRESI (en az 10 karakter), GITHUB_TOKEN ve GITHUB_DEPO satırlarını gir.")
    st.stop()
if not s.get("girdi"):
    st.title("Neler yaptık", anchor=False)
    with st.form("giris"):
        sifre = st.text_input("Şifre", type="password", autocomplete="current-password")
        if st.form_submit_button("Gir", type="primary"):
            yeni = [t for t in yanlislar() if time.time() - t < 900]
            yanlislar()[:] = yeni
            if len(yeni) >= 10:
                st.error("Çok fazla hatalı deneme oldu. 15 dakika sonra tekrar dene.")
                st.stop()
            if hmac.compare_digest(sifre.encode(), SIFRE.encode()):
                s.girdi = True
                st.rerun()
            yanlislar().append(time.time())
            time.sleep(1.5)
            st.error("Şifre yanlış.")
    st.stop()

s.setdefault("gun", bugun())
s.setdefault("bilinen", bugun())
s.setdefault("duzenlenen", None)
s.setdefault("silinen", None)
if s.bilinen != bugun():  # gece yarısı geçti: "Bugün" yeni güne döner
    if s.gun == s.bilinen:
        s.gun = bugun()
    s.bilinen = bugun()

gun: date = s.gun
try:
    tumu = depo().liste()
    if any(not i["bitti"] and i["gun"] < bugun().isoformat() for i in tumu) and tasi():
        tumu = depo().liste()
except KayitHatasi as e:
    st.error(str(e))
    st.button("Tekrar dene")
    st.stop()
isler = sirala([i for i in tumu if i["gun"] == gun.isoformat()])
biten = sum(i["bitti"] for i in isler)
fark = (gun - bugun()).days
uzun = f"{gun.day} {AYLAR[gun.month - 1]} {GUNLER[gun.weekday()]}"

with st.container(horizontal=True, vertical_alignment="bottom"):
    st.title({0: "Bugün", 1: "Yarın", -1: "Dün"}.get(fark, uzun), anchor=False)
    st.button("", icon=":material/chevron_left:", key="onceki", help="Önceki gün",
              on_click=git, args=(gun - timedelta(days=1),))
    if fark:
        st.button("Bugün", key="bugune", on_click=git, args=(bugun(),))
    st.button("", icon=":material/chevron_right:", key="sonraki", help="Sonraki gün",
              on_click=git, args=(gun + timedelta(days=1),))

if not isler:
    durum = "henüz iş yazılmadı"
elif biten == len(isler):
    durum = "hepsi bitti"
else:
    durum = f"{len(isler)} işin {biten} tanesi bitti, {len(isler) - biten} kaldı"
    if bekleyen := sum(map(beklemede, isler)):
        durum += f" ({bekleyen} beklemede)"
st.markdown(f"**{uzun} · {durum}**")

if s.get("hata"):
    st.error(s.pop("hata"))

with st.container(key="pad"):
    st.progress(biten / len(isler) if isler else 0.0)
    with st.form("ekle_form", clear_on_submit=True):
        with st.container(horizontal=True):
            st.text_input("Yeni iş", key="yeni", max_chars=300, placeholder="Yapılacak işi yaz",
                          label_visibility="collapsed")
            st.form_submit_button("Ekle", type="primary", on_click=ekle)

    for i in isler:
        id_ = i["id"]
        onemli = bool(i["oncelik"]) and not i["bitti"]
        with st.container(horizontal=True, vertical_alignment="center", key=f"satir_{'onemli_' if onemli else 'bekle_' if beklemede(i) else ''}{id_}"):
            if s.duzenlenen == id_:
                st.text_input("İşi düzenle", value=i["metin"], key=f"d_{id_}", max_chars=300,
                              label_visibility="collapsed")
                st.button("Kaydet", key=f"k_{id_}", on_click=duzenle_kaydet, args=(id_,))
                continue
            s[f"c_{id_}"] = bool(i["bitti"])
            st.checkbox(duz(i["metin"]), key=f"c_{id_}", on_change=isaretle, args=(id_,), width="stretch")
            if beklemede(i):
                st.caption("Beklemede", width="content")
            if i["bitis"]:
                st.caption(datetime.fromisoformat(i["bitis"]).astimezone(TZ).strftime("%H:%M"), width="content")
            elif i.get("ilk") and i["ilk"] < i["gun"]:
                ilk = date.fromisoformat(i["ilk"])
                st.caption(f"{ilk.day} {AYLAR[ilk.month - 1][:3]}", width="content")
            if not i["bitti"]:
                st.button("", icon=":material/star:", key=f"{'p1' if onemli else 'p0'}_{id_}", type="tertiary",
                          help="Önceliği kaldır" if onemli else "Önceliklendir, en üste taşı",
                          on_click=oncelik, args=(id_, onemli))
                st.button("", icon=":material/pause:", key=f"{'b1' if beklemede(i) else 'b0'}_{id_}", type="tertiary",
                          help="Beklemeden çıkar" if beklemede(i) else "Beklemeye al, en alta at",
                          on_click=beklet, args=(id_, beklemede(i)))
            st.button("", icon=":material/edit:", key=f"e_{id_}", type="tertiary", help="Düzenle",
                      on_click=duzenle_ac, args=(id_,))
            st.button("", icon=":material/close:", key=f"x_{id_}", type="tertiary", help="Sil",
                      on_click=sil, args=(i,))

if s.silinen:
    st.button("Silinen işi geri al", icon=":material/undo:", on_click=geri_al)
