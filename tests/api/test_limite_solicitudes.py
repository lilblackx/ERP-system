"""Limite de solicitudes en memoria (app/api/limite.py), con un reloj falso: sin base de datos ni esperas."""

import threading

from app.api.limite import LimiteDeSolicitudes


class Reloj:
    def __init__(self):
        self.ahora = 1000.0

    def __call__(self):
        return self.ahora


def test_permite_hasta_el_maximo_y_rechaza_el_resto():
    limite = LimiteDeSolicitudes(3, 60, Reloj())

    assert [limite.permitir("a") for _ in range(5)] == [True, True, True, False, False]


def test_cada_clave_lleva_su_propia_cuenta():
    limite = LimiteDeSolicitudes(1, 60, Reloj())

    assert limite.permitir("a")
    assert limite.permitir("b")
    assert not limite.permitir("a")


def test_al_pasar_la_ventana_vuelve_a_permitir():
    reloj = Reloj()
    limite = LimiteDeSolicitudes(2, 60, reloj)
    limite.permitir("a")
    limite.permitir("a")
    assert not limite.permitir("a")

    reloj.ahora += 59
    assert not limite.permitir("a")
    reloj.ahora += 1
    assert limite.permitir("a")


def test_una_solicitud_rechazada_no_alarga_el_bloqueo():
    reloj = Reloj()
    limite = LimiteDeSolicitudes(1, 60, reloj)
    limite.permitir("a")
    for _ in range(10):
        reloj.ahora += 5
        assert not limite.permitir("a")

    reloj.ahora += 11  # 61 s desde la unica solicitud aceptada
    assert limite.permitir("a")


def test_las_claves_vencidas_se_descartan_para_no_crecer_sin_fin():
    reloj = Reloj()
    limite = LimiteDeSolicitudes(1, 60, reloj)
    for n in range(2000):
        limite.permitir(f"usuario{n}")
    reloj.ahora += 61

    limite.permitir("nuevo")

    assert len(limite._por_clave) < 10


def test_con_hilos_a_la_vez_nunca_pasa_mas_del_maximo():
    limite = LimiteDeSolicitudes(10, 60, Reloj())
    aceptadas = []

    def intentar():
        for _ in range(20):
            if limite.permitir("a"):
                aceptadas.append(1)

    hilos = [threading.Thread(target=intentar) for _ in range(8)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()

    assert len(aceptadas) == 10
