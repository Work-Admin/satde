"""Pruebas automáticas de SATDE. Ejecutar desde la raíz del proyecto:  python -m pytest -v"""
import io
import os
import re
import tempfile

os.environ["SATDE_DB"] = os.path.join(tempfile.mkdtemp(), "satde_pruebas.db")

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app import auth
from app import riesgo, servicios
from app.main import app


@pytest.fixture
def cliente():
    with TestClient(app) as c:
        yield c


def ingresar(cliente, usuario, clave):
    return cliente.post("/login/", data={"usuario": usuario, "clave": clave})


def test_motor_gabriela_57_alto():
    est = {"fecha_nacimiento": "2020-03-15", "porcentaje_inasistencia": 26.7,
           "areas_perdidas": 4, "repitente": 1, "sisben_ab": 1}
    res = riesgo.calcular(est, 1)
    assert res["puntaje"] == 57
    assert res["nivel"] == "ALTO"
    assert len(res["detalle"]) == 4


def test_motor_limites_de_nivel():
    assert riesgo.nivel_de(55) == "ALTO"
    assert riesgo.nivel_de(54) == "MEDIO"
    assert riesgo.nivel_de(25) == "MEDIO"
    assert riesgo.nivel_de(24) == "BAJO"


def test_sin_sesion_redirige_al_login(cliente):
    r = cliente.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login/"


def test_api_sin_sesion_responde_401(cliente):
    assert cliente.get("/api/students").status_code == 401


def test_login_con_clave_incorrecta(cliente):
    r = ingresar(cliente, "orientadora", "clave-equivocada")
    assert "Usuario o contraseña incorrectos" in r.text


def test_login_correcto_llega_al_dashboard(cliente):
    r = ingresar(cliente, "orientadora", "Orienta2026!")
    assert r.url.path == "/dashboard"
    assert "Estudiantes activos" in r.text


def test_docente_no_puede_crear(cliente):
    ingresar(cliente, "docente", "Docente2026!")
    r = cliente.post("/api/students", json={"documento": "2000000099", "nombres": "X", "apellidos": "Y",
                                            "fecha_nacimiento": "2014-01-01", "grupo": "6-A"})
    assert r.status_code == 403


def test_api_ficha_gabriela(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/api/students/1")
    datos = r.json()
    assert r.status_code == 200
    assert datos["puntaje"] == 57
    assert len(datos["factores"]) == 4


def test_crear_estudiante_calcula_riesgo(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.post("/api/students", json={
        "documento": "2000000001", "nombres": "Ana María", "apellidos": "Pérez Gómez",
        "fecha_nacimiento": "2014-05-02", "grupo": "6-A",
        "porcentaje_inasistencia": 12.5, "areas_perdidas": 1, "trabajo_infantil": True})
    assert r.status_code == 201
    assert r.json()["puntaje"] == 27
    assert r.json()["nivel"] == "MEDIO"


def test_documento_repetido_es_rechazado(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.post("/api/students", json={"documento": "1000000002", "nombres": "Copia", "apellidos": "X",
                                            "fecha_nacimiento": "2014-01-01", "grupo": "6-A"})
    assert r.status_code == 409


def test_documento_invalido_es_rechazado(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.post("/api/students", json={"documento": "abc", "nombres": "X", "apellidos": "Y",
                                            "fecha_nacimiento": "2014-01-01", "grupo": "6-A"})
    assert r.status_code == 422


def test_riesgo_alto_genera_alerta(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    antes = cliente.get("/api/dashboard/resumen").json()["alertas_nuevas"]
    r = cliente.post("/api/students", json={
        "documento": "2000000003", "nombres": "Prueba", "apellidos": "Alerta",
        "fecha_nacimiento": "2012-03-03", "grupo": "8-A", "porcentaje_inasistencia": 30,
        "areas_perdidas": 4, "repitente": True, "trabajo_infantil": True})
    assert r.json()["nivel"] == "ALTO"
    despues = cliente.get("/api/dashboard/resumen").json()["alertas_nuevas"]
    assert despues == antes + 1
    
def test_importar_csv_con_un_error(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    csv = ("documento;nombres;apellidos;fecha_nacimiento;grupo;porcentaje_inasistencia;areas_perdidas\n"
           "3000000001;Eva;Sol;2013-03-03;7-A;21;0\n"
           "3000000002;Leo;Mar;2013-03-03;9-Z;0;0\n")
    r = cliente.post("/api/upload", files={"archivo": ("estudiantes.csv", csv.encode(), "text/csv")})
    assert r.status_code == 200
    assert r.json()["creados"] == 1
    assert r.json()["errores"][0]["fila"] == 3
    
# ---------- búsqueda de estudiantes (TS-39) ----------

def test_busqueda_encuentra_estudiante(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"q": "Gabriela"})
    assert r.status_code == 200
    assert "Gabriela" in r.text
    assert "resultado(s) para" in r.text


def test_busqueda_sin_resultados(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"q": "zzzz"})
    assert r.status_code == 200
    assert "No se encontraron estudiantes" in r.text


def test_busqueda_resiste_inyeccion_sql(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"q": "' OR 1=1 --"})
    assert r.status_code == 200
    assert "No se encontraron estudiantes" in r.text
    
# ---------- filtro por nivel de riesgo (TS-13) ----------

def test_filtro_nivel_alto(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"nivel": "ALTO"})
    assert r.status_code == 200
    assert "nivel ALTO" in r.text
    assert "nivel MEDIO" not in r.text
    assert "nivel BAJO" not in r.text


def test_filtro_nivel_invalido_se_ignora(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    sin_filtro = cliente.get("/estudiantes/")
    invalido = cliente.get("/estudiantes/", params={"nivel": "CRITICO"})
    assert invalido.status_code == 200
    paginas_sin_filtro = re.search(r"Página 1 de \d+", sin_filtro.text).group()
    paginas_invalido = re.search(r"Página 1 de \d+", invalido.text).group()
    assert paginas_invalido == paginas_sin_filtro
    assert "con riesgo" not in invalido.text
    
# ---------- paginación de la lista ----------

def contar_filas(html):
    return len(re.findall(r'href="/estudiantes/\d+/"', html))


def test_paginacion_muestra_20(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/")
    assert r.status_code == 200
    assert contar_filas(r.text) == 20
    assert "Página 1 de" in r.text


def test_paginacion_fuera_de_rango(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"pagina": 999})
    assert r.status_code == 200
    assert contar_filas(r.text) >= 1
    assert "Siguiente" not in r.text
    
# ---------- gestión de usuarios (TS-23) ----------

def test_admin_ve_usuarios(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = cliente.get("/usuarios/")
    assert r.status_code == 200
    assert "orientadora" in r.text
    assert "docente" in r.text
    assert "pbkdf2" not in r.text


def test_orientadora_no_ve_usuarios(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/usuarios/", follow_redirects=False)
    assert r.status_code == 303
    
def crear_usuario(cliente, **cambios):
    datos = {"usuario": "prueba.uno", "nombre": "Usuario de prueba", "rol": "docente",
             "clave": "Clave2026!", "clave2": "Clave2026!"}
    datos.update(cambios)
    return cliente.post("/usuarios/nuevo/", data=datos)


def test_admin_crea_usuario_y_este_ingresa(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = crear_usuario(cliente)
    assert r.url.path == "/usuarios/"
    assert "prueba.uno" in r.text
    cliente.get("/logout/")
    r = ingresar(cliente, "prueba.uno", "Clave2026!")
    assert r.url.path == "/dashboard"


def test_usuario_repetido_es_rechazado(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = crear_usuario(cliente, usuario="orientadora")
    assert "Ese usuario ya existe." in r.text


def test_clave_corta_es_rechazada(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = crear_usuario(cliente, usuario="prueba.dos", clave="123", clave2="123")
    assert "al menos 8 caracteres" in r.text
    
def test_usuario_desactivado_no_ingresa(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = crear_usuario(cliente, usuario="prueba.tres")
    uid = re.search(r"<td>prueba\.tres</td>.*?/usuarios/(\d+)/estado/", r.text, re.S).group(1)
    r = cliente.post(f"/usuarios/{uid}/estado/")
    assert "Desactivar usuario: prueba.tres" in r.text
    cliente.get("/logout/")
    r = ingresar(cliente, "prueba.tres", "Clave2026!")
    assert "Usuario o contraseña incorrectos" in r.text


def test_admin_no_se_desactiva_a_si_mismo(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = cliente.post("/usuarios/1/estado/")
    assert "No puede desactivar su propio usuario." in r.text
    assert cliente.get("/usuarios/").status_code == 200
    
# ---------- tendencias para gráficos ----------

def test_api_tendencias_por_grado(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/api/dashboard/tendencias")
    assert r.status_code == 200
    datos = r.json()
    assert len(datos) >= 1
    grados = [d["grado"] for d in datos]
    assert grados == sorted(grados)
    for d in datos:
        assert 0 <= d["porcentaje_alto"] <= 100
        assert 0 <= d["inasistencia_promedio"] <= 100
    resumen = cliente.get("/api/dashboard/resumen").json()
    assert sum(d["estudiantes"] for d in datos) == resumen["estudiantes_activos"]
    
def test_api_tendencias_sin_sesion(cliente):
    assert cliente.get("/api/dashboard/tendencias").status_code == 401
    
def test_dashboard_tiene_grafico_de_tendencias(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/dashboard")
    assert r.status_code == 200
    assert 'id="grafico-tendencias"' in r.text
    assert "/api/dashboard/tendencias" in r.text
    
# ---------- autenticación JWT para la API (TS-25) ----------

def pedir_token(cliente, usuario, clave):
    return cliente.post("/api/token", data={"username": usuario, "password": clave})


def test_token_jwt_permite_usar_api(cliente):
    r = pedir_token(cliente, "orientadora", "Orienta2026!")
    assert r.status_code == 200
    token = r.json()["access_token"]
    r = cliente.get("/api/dashboard/resumen", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert "estudiantes_activos" in r.json()


def test_token_clave_incorrecta(cliente):
    assert pedir_token(cliente, "orientadora", "otra-clave").status_code == 401


def test_token_alterado_es_rechazado(cliente):
    token = pedir_token(cliente, "orientadora", "Orienta2026!").json()["access_token"]
    alterado = token[:-1] + ("A" if token[-1] != "A" else "B")
    r = cliente.get("/api/dashboard/resumen", headers={"Authorization": f"Bearer {alterado}"})
    assert r.status_code == 401


def test_token_vencido_es_rechazado(cliente):
    vencido = auth.crear_token(2, minutos=-1)
    r = cliente.get("/api/dashboard/resumen", headers={"Authorization": f"Bearer {vencido}"})
    assert r.status_code == 401
    
# ---------- exportación de estudiantes (TS-19) y filtro por grupo (TS-37) ----------

def test_exportar_excel(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/exportar.xlsx")
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    assert r.content[:2] == b"PK"


def test_exportar_pdf(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/exportar.pdf")
    assert r.status_code == 200
    assert r.content[:4] == b"%PDF"


def test_docente_no_exporta(cliente):
    ingresar(cliente, "docente", "Docente2026!")
    r = cliente.get("/estudiantes/exportar.xlsx", follow_redirects=False)
    assert r.status_code == 303


def test_filtro_por_grupo(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/estudiantes/", params={"grupo": "6-A"})
    assert r.status_code == 200
    assert "<td>6-A</td>" in r.text
    assert "<td>5-A</td>" not in r.text
    
# ---------- intentos fallidos de acceso (TS-49) ----------

def test_bloqueo_tras_intentos_fallidos(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    crear_usuario(cliente, usuario="prueba.bloqueo")
    cliente.get("/logout/")
    for _ in range(5):
        ingresar(cliente, "prueba.bloqueo", "clave-equivocada")
    r = ingresar(cliente, "prueba.bloqueo", "Clave2026!")
    assert "Demasiados intentos fallidos" in r.text
    assert r.url.path != "/dashboard"


def test_ingreso_correcto_reinicia_contador(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    crear_usuario(cliente, usuario="prueba.reinicio")
    cliente.get("/logout/")
    for _ in range(4):
        ingresar(cliente, "prueba.reinicio", "clave-equivocada")
    ingresar(cliente, "prueba.reinicio", "Clave2026!")
    cliente.get("/logout/")
    for _ in range(4):
        ingresar(cliente, "prueba.reinicio", "clave-equivocada")
    r = ingresar(cliente, "prueba.reinicio", "Clave2026!")
    assert r.url.path == "/dashboard"
    
def test_admin_ve_intentos_fallidos(cliente):
    ingresar(cliente, "usuario.inventado", "cualquier-cosa")
    ingresar(cliente, "admin", "Admin2026!")
    r = cliente.get("/seguridad/intentos/")
    assert r.status_code == 200
    assert "<td>usuario.inventado</td>" in r.text


def test_dashboard_admin_avisa_intentos(cliente):
    ingresar(cliente, "otro.inventado", "cualquier-cosa")
    r = ingresar(cliente, "admin", "Admin2026!")
    assert "intento(s) fallido(s)" in r.text
    assert "/seguridad/intentos/" in r.text


def test_orientadora_no_ve_seguridad(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/seguridad/intentos/", follow_redirects=False)
    assert r.status_code == 303
    
# ---------- listado crítico (TS-51) ----------

def test_listado_critico_solo_riesgo_alto(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/seguimiento/criticos.xlsx")
    assert r.status_code == 200
    hoja = load_workbook(io.BytesIO(r.content)).active
    encabezados = [c.value for c in hoja[1]]
    assert "Seguimiento" in encabezados
    col = encabezados.index("Puntaje")
    puntajes = [fila[col] for fila in hoja.iter_rows(min_row=2, values_only=True)]
    assert puntajes
    assert all(p >= riesgo.UMBRAL_ALTO for p in puntajes)


def test_docente_no_descarga_listado_critico(cliente):
    ingresar(cliente, "docente", "Docente2026!")
    r = cliente.get("/seguimiento/criticos.xlsx", follow_redirects=False)
    assert r.status_code == 303
    
# ---------- frecuencia de uso (TS-41) ----------

def ingresos_de(cliente, usuario):
    html = cliente.get("/seguridad/uso/").text
    m = re.search(rf'data-usuario="{re.escape(usuario)}" data-ingresos="(\d+)"', html)
    assert m, f"{usuario} no aparece en la tabla de uso"
    return int(m.group(1))


def test_uso_cuenta_ingresos(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    antes = ingresos_de(cliente, "orientadora")
    cliente.get("/logout/")
    cliente.post("/login/", data={"usuario": "orientadora", "clave": "equivocada"})
    ingresar(cliente, "orientadora", "Orienta2026!")
    cliente.get("/logout/")
    ingresar(cliente, "admin", "Admin2026!")
    assert ingresos_de(cliente, "orientadora") == antes + 1


def test_orientadora_no_ve_uso(cliente):
    ingresar(cliente, "orientadora", "Orienta2026!")
    r = cliente.get("/seguridad/uso/", follow_redirects=False)
    assert r.status_code == 303
    
# ---------- indicadores de asistencia (TS-55) ----------

def test_docente_ve_asistencia_y_detalle_cuadra(cliente):
    ingresar(cliente, "docente", "Docente2026!")
    r = cliente.get("/asistencia/")
    assert r.status_code == 200
    m = re.search(r'data-grupo="([^"]+)" data-criticos="(\d+)"', r.text)
    assert m
    nombre, criticos = m.group(1), int(m.group(2))
    detalle = cliente.get("/asistencia/", params={"grupo": nombre}).text
    valores = [float(v) for v in re.findall(r'data-inasistencia="([\d.]+)"', detalle)]
    assert valores
    assert sum(1 for v in valores if v >= servicios.INASISTENCIA_CRITICA) == criticos


def test_asistencia_grupo_inexistente(cliente):
    ingresar(cliente, "docente", "Docente2026!")
    r = cliente.get("/asistencia/", params={"grupo": "no-existe"})
    assert r.status_code == 200
    assert "El grupo no existe" in r.text
    assert "data-inasistencia" not in r.text
    
# ---------- periodos académicos (TS-53) ----------

def test_admin_crea_periodo(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = cliente.post("/periodos/nuevo/", data={
        "nombre": "2027 - Periodo 1", "fecha_inicio": "2027-01-25", "fecha_fin": "2027-04-02"})
    assert r.status_code == 200
    assert 'data-periodo="2027 - Periodo 1"' in r.text


def test_periodo_que_se_cruza_es_rechazado(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    r = cliente.post("/periodos/nuevo/", data={
        "nombre": "Cruzado", "fecha_inicio": "2026-10-01", "fecha_fin": "2026-12-15"})
    assert "se cruzan con el periodo 2026 - Periodo 4" in r.text
    assert 'data-periodo="Cruzado"' not in r.text


def test_activar_periodo_deja_solo_uno(cliente):
    ingresar(cliente, "admin", "Admin2026!")
    html = cliente.post("/periodos/nuevo/", data={
        "nombre": "2027 - Periodo 2", "fecha_inicio": "2027-04-12", "fecha_fin": "2027-06-18"}).text
    pid = re.search(r'data-periodo="2027 - Periodo 2" data-id="(\d+)"', html).group(1)
    html = cliente.post(f"/periodos/{pid}/activar/").text
    assert re.findall(r'data-id="(\d+)" data-activo="1"', html) == [pid]
    assert "Periodo: 2027 - Periodo 2" in html