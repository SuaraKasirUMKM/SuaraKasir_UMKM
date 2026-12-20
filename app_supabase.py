import streamlit as st
import pandas as pd
import numpy as np
import hashlib
import secrets
import re
from datetime import datetime
from streamlit_mic_recorder import speech_to_text
from supabase import create_client
import os

def get_config_secret(name):
    try:
        return st.secrets[name]
    except Exception:
        return os.environ.get(name)



# ==========================================
# 1. KONFIGURASI DAN KONEKSI SUPABASE
# ==========================================

st.set_page_config(
    page_title="SuaraKasir UMKM",
    page_icon="🛒",
    layout="wide"
)

@st.cache_resource
def get_supabase():
    url = get_config_secret("SUPABASE_URL")
    key = get_config_secret("SUPABASE_SECRET_KEY")

    if not url or not key:
        raise RuntimeError(
            "SUPABASE_URL atau SUPABASE_SECRET_KEY belum tersedia "
            "di Google Colab Secrets. Pastikan Akses notebook aktif."
        )

    return create_client(url, key)

try:
    supabase = get_supabase()
except Exception as e:
    st.error(f"Gagal menghubungkan ke Supabase: {e}")
    st.stop()


# ==========================================
# 2. FUNGSI AKUN
# ==========================================

def hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        salt.encode(),
        100000
    ).hex()


def register_user(username, password):
    username = username.strip().lower()

    if not username or not password:
        return False, "Username dan password harus diisi."

    salt = secrets.token_hex(16)
    password_hash = hash_password(password, salt)

    try:
        supabase.table("users").insert({
            "username": username,
            "salt": salt,
            "password_hash": password_hash
        }).execute()
        return True, "Pendaftaran berhasil. Silakan login."
    except Exception as e:
        error_text = str(e).lower()
        if "duplicate" in error_text or "23505" in error_text or "unique" in error_text:
            return False, "Username sudah digunakan."
        return False, f"Gagal mendaftar: {e}"


def login_user(username, password):
    try:
        result = (
            supabase.table("users")
            .select("id, username, salt, password_hash")
            .eq("username", username.strip().lower())
            .limit(1)
            .execute()
        )
        rows = result.data or []
    except Exception as e:
        st.error(f"Gagal memeriksa akun: {e}")
        return None

    if not rows:
        return None

    row = rows[0]
    entered_hash = hash_password(password, row["salt"])

    if secrets.compare_digest(entered_hash, row["password_hash"]):
        return {"id": row["id"], "username": row["username"]}

    return None


# ==========================================
# 3. FUNGSI PRODUK
# ==========================================

def get_products(user_id):
    result = (
        supabase.table("products")
        .select("id, name, price")
        .eq("user_id", user_id)
        .order("name")
        .execute()
    )
    rows = result.data or []
    return pd.DataFrame(rows, columns=["id", "name", "price"]).rename(
        columns={"name": "nama", "price": "harga"}
    )


def add_product(user_id, name, price):
    try:
        supabase.table("products").insert({
            "user_id": user_id,
            "name": name.strip(),
            "price": int(price)
        }).execute()
        return True, "Produk berhasil ditambahkan."
    except Exception as e:
        error_text = str(e).lower()
        if "duplicate" in error_text or "23505" in error_text or "unique" in error_text:
            return False, "Nama produk sudah ada."
        return False, f"Gagal menambahkan produk: {e}"


def update_product(user_id, product_id, price):
    supabase.table("products").update({
        "price": int(price)
    }).eq("id", int(product_id)).eq("user_id", user_id).execute()


def delete_product(user_id, product_id):
    supabase.table("products").delete().eq(
        "id", int(product_id)
    ).eq("user_id", user_id).execute()


# ==========================================
# 4. FUNGSI KERANJANG DAN INPUT SUARA
# ==========================================

def add_to_cart(product_id, name, price, quantity):
    cart = st.session_state.cart
    product_id = int(product_id)

    if product_id in cart:
        cart[product_id]["jumlah"] += int(quantity)
    else:
        cart[product_id] = {
            "nama": name,
            "harga": int(price),
            "jumlah": int(quantity)
        }


def parse_voice(text, products):
    text = text.lower()
    text = re.sub(r"\b(saya mau|tolong|belikan|beli|pesan)\b", " ", text)
    text = text.replace("dan", ",")
    text = re.sub(r"\s+", " ", text).strip()

    number_words = {
        "satu": 1, "dua": 2, "tiga": 3, "empat": 4,
        "lima": 5, "enam": 6, "tujuh": 7, "delapan": 8,
        "sembilan": 9, "sepuluh": 10
    }

    added = []
    for _, product in products.iterrows():
        name = str(product["nama"]).lower()
        pattern = r"(?:(\d+|" + "|".join(number_words.keys()) + r")\s+)?"
        pattern += re.escape(name)

        matches = re.findall(pattern, text)

        for match in matches:
            if not match:
                quantity = 1
            elif match.isdigit():
                quantity = int(match)
            else:
                quantity = number_words.get(match, 1)

            if quantity > 0:
                add_to_cart(
                    int(product["id"]),
                    product["nama"],
                    int(product["harga"]),
                    quantity
                )
                added.append(f"{quantity} {product['nama']}")

    return added


# ==========================================
# 5. FUNGSI TRANSAKSI DAN STRUK
# ==========================================

def save_sale(user_id, cart, total, payment):
    change = int(payment) - int(total)
    created_at = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    sale_result = supabase.table("sales").insert({
        "user_id": user_id,
        "created_at": created_at,
        "total": int(total),
        "payment": int(payment),
        "change_amount": int(change)
    }).execute()

    if not sale_result.data:
        raise RuntimeError("Transaksi utama tidak mengembalikan ID.")

    sale_id = sale_result.data[0]["id"]

    detail_rows = []
    for item in cart.values():
        subtotal = int(item["harga"]) * int(item["jumlah"])
        detail_rows.append({
            "sale_id": sale_id,
            "product_name": item["nama"],
            "quantity": int(item["jumlah"]),
            "price": int(item["harga"]),
            "subtotal": int(subtotal)
        })

    try:
        if detail_rows:
            supabase.table("sale_items").insert(detail_rows).execute()
    except Exception:
        # Hindari meninggalkan transaksi utama tanpa detail jika insert detail gagal.
        supabase.table("sales").delete().eq("id", sale_id).eq(
            "user_id", user_id
        ).execute()
        raise

    return sale_id, created_at, change


def get_history(user_id):
    result = (
        supabase.table("sales")
        .select("id, created_at, total, payment, change_amount")
        .eq("user_id", user_id)
        .order("id", desc=True)
        .execute()
    )

    rows = result.data or []
    df = pd.DataFrame(rows)

    if df.empty:
        return pd.DataFrame(
            columns=["ID", "Tanggal", "Total", "Bayar", "Kembalian"]
        )

    return df.rename(columns={
        "id": "ID",
        "created_at": "Tanggal",
        "total": "Total",
        "payment": "Bayar",
        "change_amount": "Kembalian"
    })[["ID", "Tanggal", "Total", "Bayar", "Kembalian"]]


def get_sale_items(sale_id):
    result = (
        supabase.table("sale_items")
        .select("product_name, quantity, price, subtotal")
        .eq("sale_id", int(sale_id))
        .execute()
    )

    rows = result.data or []
    return pd.DataFrame(rows).rename(columns={
        "product_name": "Produk",
        "quantity": "Jumlah",
        "price": "Harga",
        "subtotal": "Subtotal"
    })[["Produk", "Jumlah", "Harga", "Subtotal"]]


def make_receipt(sale_id, username, created_at, cart, total, payment, change):
    lines = [
        "          SUARAKASIR UMKM",
        "================================",
        f"Kasir       : {username}",
        f"No. Transaksi: {sale_id}",
        f"Tanggal     : {created_at}",
        "--------------------------------"
    ]

    for item in cart.values():
        subtotal = item["harga"] * item["jumlah"]
        lines.append(item["nama"])
        lines.append(
            f"{item['jumlah']} x Rp{item['harga']:,} = Rp{subtotal:,}"
        )

    lines.extend([
        "--------------------------------",
        f"TOTAL      : Rp{total:,}",
        f"BAYAR      : Rp{payment:,}",
        f"KEMBALIAN  : Rp{change:,}",
        "================================",
        "       Terima kasih!"
    ])

    return "\n".join(lines)


# ==========================================
# 6. TAMPILAN LOGIN DAN REGISTRASI
# ==========================================

if "user" not in st.session_state:
    st.session_state.user = None

if "cart" not in st.session_state:
    st.session_state.cart = {}

if "last_voice" not in st.session_state:
    st.session_state.last_voice = ""

st.title("🛒 SuaraKasir UMKM")
st.caption("Aplikasi kasir sederhana dengan input suara dan manual.")

if st.session_state.user is None:
    tab_login, tab_register = st.tabs(["Login", "Daftar Akun"])

    with tab_login:
        st.subheader("Masuk ke Akun")
        username = st.text_input("Username", key="login_username")
        password = st.text_input("Password", type="password", key="login_password")

        if st.button("Login", use_container_width=True):
            user = login_user(username, password)

            if user:
                st.session_state.user = user
                st.session_state.cart = {}
                st.rerun()
            else:
                st.error("Username atau password salah.")

    with tab_register:
        st.subheader("Buat Akun UMKM")
        new_username = st.text_input("Buat username", key="reg_username")
        new_password = st.text_input(
            "Buat password", type="password", key="reg_password"
        )
        confirm_password = st.text_input(
            "Ulangi password", type="password", key="reg_confirm"
        )

        if st.button("Daftar", use_container_width=True):
            if new_password != confirm_password:
                st.error("Password tidak sama.")
            elif len(new_password) < 6:
                st.error("Password minimal 6 karakter.")
            else:
                success, message = register_user(new_username, new_password)
                if success:
                    st.success(message)
                else:
                    st.error(message)

    st.stop()


# ==========================================
# 7. MENU UTAMA SETELAH LOGIN
# ==========================================

user = st.session_state.user
user_id = user["id"]

with st.sidebar:
    st.success(f"Login sebagai: {user['username']}")
    menu = st.radio(
        "Menu",
        ["Kasir", "Kelola Produk", "Riwayat Transaksi"]
    )

    if st.button("Logout", use_container_width=True):
        st.session_state.user = None
        st.session_state.cart = {}
        st.session_state.last_voice = ""
        st.rerun()

try:
    products = get_products(user_id)
except Exception as e:
    st.error(f"Gagal mengambil data produk dari Supabase: {e}")
    st.stop()


# ==========================================
# 8. MENU KELOLA PRODUK
# ==========================================

if menu == "Kelola Produk":
    st.header("📦 Kelola Produk")

    with st.form("form_tambah_produk"):
        st.subheader("Tambah Produk")
        name = st.text_input("Nama produk")
        price = st.number_input("Harga produk (Rp)", min_value=0, step=500)
        submit = st.form_submit_button("Simpan Produk")

        if submit:
            if name.strip() and price > 0:
                success, message = add_product(user_id, name, price)
                if success:
                    st.success(message)
                    st.rerun()
                else:
                    st.error(message)
            else:
                st.warning("Isi nama dan harga produk dengan benar.")

    st.divider()
    st.subheader("Daftar Produk")

    try:
        products = get_products(user_id)
    except Exception as e:
        st.error(f"Gagal memuat produk: {e}")
        st.stop()

    if products.empty:
        st.info("Belum ada produk. Silakan tambahkan produk.")
    else:
        st.dataframe(
            products[["nama", "harga"]],
            use_container_width=True,
            hide_index=True
        )

        selected_id = st.selectbox(
            "Pilih produk untuk diubah atau dihapus",
            products["id"].tolist(),
            format_func=lambda pid: products.loc[
                products["id"] == pid, "nama"
            ].iloc[0]
        )

        selected_product = products[products["id"] == selected_id].iloc[0]

        new_price = st.number_input(
            "Harga baru (Rp)",
            min_value=0,
            value=int(selected_product["harga"]),
            step=500
        )

        col1, col2 = st.columns(2)

        with col1:
            if st.button("Ubah Harga", use_container_width=True):
                if new_price > 0:
                    try:
                        update_product(user_id, selected_id, new_price)
                        st.success("Harga berhasil diubah.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Gagal mengubah harga: {e}")
                else:
                    st.warning("Harga harus lebih dari nol.")

        with col2:
            if st.button("Hapus Produk", use_container_width=True):
                try:
                    delete_product(user_id, selected_id)
                    st.success("Produk berhasil dihapus.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Gagal menghapus produk: {e}")


# ==========================================
# 9. MENU KASIR
# ==========================================

elif menu == "Kasir":
    st.header("🧾 Menu Kasir")

    if products.empty:
        st.warning("Tambahkan produk terlebih dahulu melalui menu Kelola Produk.")
        st.stop()

    st.subheader("Input Pesanan Melalui Suara")

    recognized_text = speech_to_text(
        language="id",
        start_prompt="🎤 Mulai bicara",
        stop_prompt="⏹ Berhenti",
        just_once=True,
        key="voice_input"
    )

    if recognized_text:
        st.write("Hasil pengenalan suara:", recognized_text)

        if recognized_text != st.session_state.last_voice:
            added = parse_voice(recognized_text, products)
            st.session_state.last_voice = recognized_text

            if added:
                st.success("Pesanan ditambahkan: " + ", ".join(added))
                st.rerun()
            else:
                st.warning(
                    "Nama produk tidak dikenali. Coba ucapkan sesuai nama produk."
                )

    st.divider()
    st.subheader("Input Pesanan Manual")

    col1, col2 = st.columns(2)

    with col1:
        selected_id = st.selectbox(
            "Pilih produk",
            products["id"].tolist(),
            format_func=lambda pid: products.loc[
                products["id"] == pid, "nama"
            ].iloc[0]
        )

    selected_product = products[products["id"] == selected_id].iloc[0]

    with col2:
        quantity = st.number_input(
            "Jumlah",
            min_value=1,
            value=1,
            step=1
        )

    st.write(f"Harga: Rp{int(selected_product['harga']):,}")

    if st.button("Tambahkan ke Keranjang", use_container_width=True):
        add_to_cart(
            int(selected_product["id"]),
            selected_product["nama"],
            int(selected_product["harga"]),
            int(quantity)
        )
        st.success("Produk ditambahkan ke keranjang.")
        st.rerun()

    st.divider()
    st.subheader("🛒 Keranjang Belanja")

    if not st.session_state.cart:
        st.info("Keranjang masih kosong.")
    else:
        cart = st.session_state.cart

        cart_rows = []
        for pid, item in cart.items():
            cart_rows.append({
                "ID": pid,
                "Produk": item["nama"],
                "Harga": item["harga"],
                "Jumlah": item["jumlah"],
                "Subtotal": item["harga"] * item["jumlah"]
            })

        cart_df = pd.DataFrame(cart_rows)
        st.dataframe(
            cart_df[["Produk", "Harga", "Jumlah", "Subtotal"]],
            use_container_width=True,
            hide_index=True
        )

        st.write("Atur jumlah atau hapus produk:")

        for pid in list(cart.keys()):
            item = cart[pid]
            c1, c2, c3 = st.columns([3, 2, 1])

            with c1:
                st.write(item["nama"])

            with c2:
                new_qty = st.number_input(
                    "Jumlah",
                    min_value=1,
                    value=int(item["jumlah"]),
                    key=f"qty_{pid}"
                )

                if new_qty != item["jumlah"]:
                    st.session_state.cart[pid]["jumlah"] = int(new_qty)

            with c3:
                if st.button("Hapus", key=f"hapus_{pid}"):
                    del st.session_state.cart[pid]
                    st.rerun()

        total = int(np.dot(
            [item["harga"] for item in cart.values()],
            [item["jumlah"] for item in cart.values()]
        ))

        st.subheader(f"Total Belanja: Rp{total:,}")

        payment = st.number_input(
            "Uang pembayaran (Rp)",
            min_value=0,
            value=0,
            step=1000
        )

        if payment >= total:
            change = payment - total
            st.success(f"Kembalian: Rp{change:,}")
        else:
            st.warning(f"Uang kurang: Rp{total-payment:,}")

        if st.button("Simpan Transaksi", use_container_width=True):
            if payment < total:
                st.error("Pembayaran belum mencukupi.")
            else:
                try:
                    sale_id, created_at, change = save_sale(
                        user_id,
                        cart,
                        total,
                        payment
                    )

                    receipt = make_receipt(
                        sale_id,
                        user["username"],
                        created_at,
                        cart,
                        total,
                        payment,
                        change
                    )

                    st.session_state.last_receipt = receipt
                    st.session_state.cart = {}
                    st.session_state.last_voice = ""

                    st.success("Transaksi berhasil disimpan.")

                    st.download_button(
                        "Unduh Struk Transaksi",
                        data=receipt,
                        file_name=f"struk_{sale_id}.txt",
                        mime="text/plain"
                    )

                    st.text(receipt)
                except Exception as e:
                    st.error(f"Transaksi gagal disimpan: {e}")


# ==========================================
# 10. MENU RIWAYAT TRANSAKSI
# ==========================================

elif menu == "Riwayat Transaksi":
    st.header("📚 Riwayat Transaksi")

    try:
        history = get_history(user_id)
    except Exception as e:
        st.error(f"Gagal mengambil riwayat transaksi: {e}")
        st.stop()

    if history.empty:
        st.info("Belum ada transaksi.")
    else:
        total_sales = int(history["Total"].sum())
        transaction_count = len(history)

        c1, c2 = st.columns(2)
        c1.metric("Jumlah Transaksi", transaction_count)
        c2.metric("Total Penjualan", f"Rp{total_sales:,}")

        st.dataframe(history, use_container_width=True, hide_index=True)

        selected_sale = st.selectbox(
            "Pilih transaksi untuk melihat rincian",
            history["ID"].tolist()
        )

        try:
            detail = get_sale_items(selected_sale)
        except Exception as e:
            st.error(f"Gagal mengambil rincian transaksi: {e}")
            st.stop()

        st.subheader(f"Rincian Transaksi #{selected_sale}")
        st.dataframe(detail, use_container_width=True, hide_index=True)

        selected_info = history[history["ID"] == selected_sale].iloc[0]

        st.write(f"**Tanggal:** {selected_info['Tanggal']}")
        st.write(f"**Total:** Rp{int(selected_info['Total']):,}")
        st.write(f"**Bayar:** Rp{int(selected_info['Bayar']):,}")
        st.write(f"**Kembalian:** Rp{int(selected_info['Kembalian']):,}")
