"""Tests de CajaAperturaDialog tras migrar saldo_input de QDoubleSpinBox a
NumericLineEdit (NumericFieldType.AMOUNT). Sigue los patrones de
tests/ui/test_numeric_inputs.py para show()+waitExposed()+waitUntil() antes de
setFocus()/blur bajo QT_QPA_PLATFORM=offscreen."""

from decimal import Decimal
from unittest.mock import MagicMock

from app.ui.caja_apertura_dialog import CajaAperturaDialog


def _dar_foco(qtbot, campo):
    # Un campo anidado dentro de un QDialog no shown() nunca resuelve el foco logico de
    # Qt bajo QT_QPA_PLATFORM=offscreen -- hay que exponer tambien la ventana top-level
    # (el dialogo), no solo el campo, antes de pedirle el foco (ver
    # tests/ui/test_proveedor_form_dialog.py, mismo gotcha).
    campo.window().show()
    qtbot.waitExposed(campo.window())
    campo.setFocus()
    qtbot.waitUntil(campo.hasFocus)


def _revelar_card_apertura(dialogo):
    # saldo_input vive en card_apertura, que arranca oculta (self.card_apertura.hide() en
    # _build_ui) hasta que _verificar_identidad() la revela tras un login exitoso -- un
    # widget oculto nunca puede tomar foco, asi que los tests que interactuan con
    # saldo_input sin pasar por el login real necesitan revelarla a mano primero.
    dialogo.card_apertura.show()


def test_saldo_input_arranca_en_cero_formateado(qtbot):
    dialogo = CajaAperturaDialog(MagicMock())
    qtbot.addWidget(dialogo)
    assert dialogo.saldo_input.text() == "$ 0,00"
    assert dialogo.saldo_input.get_value() == Decimal("0")


def test_saldo_input_formatea_al_perder_foco(qtbot):
    dialogo = CajaAperturaDialog(MagicMock())
    qtbot.addWidget(dialogo)
    _revelar_card_apertura(dialogo)
    _dar_foco(qtbot, dialogo.saldo_input)
    qtbot.keyClicks(dialogo.saldo_input, "150000,5")
    dialogo.saldo_input.clearFocus()
    assert dialogo.saldo_input.get_value() == Decimal("150000.50")
    assert dialogo.saldo_input.text() == "$ 150.000,50"


def test_abrir_pasa_el_saldo_tecleado_al_servicio(qtbot, monkeypatch):
    dialogo = CajaAperturaDialog(MagicMock())
    qtbot.addWidget(dialogo)
    _revelar_card_apertura(dialogo)

    _dar_foco(qtbot, dialogo.saldo_input)
    qtbot.keyClicks(dialogo.saldo_input, "2500,75")
    dialogo.saldo_input.clearFocus()

    dialogo.usuario_autenticado = MagicMock(id_usuario=7)
    dialogo.caja_combo.addItem("Caja 1", 1)

    llamada = {}

    def fake_abrir_caja(session, id_caja, id_usuario, saldo_apertura):
        llamada["saldo_apertura"] = saldo_apertura
        return MagicMock()

    monkeypatch.setattr("app.ui.caja_apertura_dialog.CajaService.abrir_caja", fake_abrir_caja)

    dialogo._abrir()

    assert llamada["saldo_apertura"] == Decimal("2500.75")


# --- Aviso de "ya hay una caja abierta" justo despues de identificarse ------------------


def _verificar(qtbot, monkeypatch, motivo, cajas=()):
    from types import SimpleNamespace

    import app.ui.caja_apertura_dialog as cad

    avisos = []
    monkeypatch.setattr(
        cad.MessageBox, "warning", staticmethod(lambda p, titulo, texto: avisos.append((titulo, texto)))
    )
    monkeypatch.setattr(
        cad, "authenticate", lambda *a, **k: SimpleNamespace(id_usuario=7, nombre_usuario="ana", id_rol=None)
    )
    monkeypatch.setattr(cad.CajaService, "listar_cajas", staticmethod(lambda *a, **k: list(cajas)))
    monkeypatch.setattr(cad.CajaService, "motivo_que_impide_abrir", staticmethod(lambda *a, **k: motivo))
    dialogo = CajaAperturaDialog(MagicMock())
    qtbot.addWidget(dialogo)
    dialogo.usuario_input.setText("ana")
    dialogo.clave_input.setText("clave")
    dialogo._verificar_identidad()
    return dialogo, avisos


def _caja(id_caja, nombre, abierta):
    from datetime import datetime
    from types import SimpleNamespace

    return SimpleNamespace(
        id_caja=id_caja, nombre_caja=nombre, fecha_apertura=datetime(2026, 1, 1) if abierta else None, fecha_cierre=None
    )


def test_si_no_se_puede_abrir_avisa_al_identificarse_y_no_deja_elegir_caja(qtbot, monkeypatch):
    motivo = "En este equipo (PC-1) ya hay una caja abierta: 'Mostrador'."

    dialogo, avisos = _verificar(qtbot, monkeypatch, motivo, [_caja(2, "Deposito", False)])

    assert avisos == [("Ya hay una caja abierta", motivo)]
    assert dialogo.card_apertura.isHidden()
    assert dialogo.caja_combo.count() == 0
    assert dialogo._verificado is False


def test_un_turno_viejo_sin_equipo_que_abrio_esta_estacion_tambien_bloquea(qtbot, monkeypatch):
    from app.utils.caja_local import guardar_caja_local

    guardar_caja_local(1)
    cajas = [_caja(1, "Mostrador", True), _caja(2, "Deposito", False)]

    dialogo, avisos = _verificar(qtbot, monkeypatch, None, cajas)

    assert len(avisos) == 1
    assert "En este equipo ya hay una caja abierta: 'Mostrador'" in avisos[0][1]
    assert dialogo.card_apertura.isHidden()


def test_sin_impedimento_ofrece_las_cajas_cerradas(qtbot, monkeypatch):
    dialogo, avisos = _verificar(qtbot, monkeypatch, None, [_caja(2, "Deposito", False)])

    assert avisos == []
    assert dialogo.caja_combo.count() == 1
    assert not dialogo.card_apertura.isHidden()
