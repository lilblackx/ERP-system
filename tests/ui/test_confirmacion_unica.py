"""La confirmacion es un componente GLOBAL (app/ui/confirmacion.py): ninguna pantalla pregunta "¿seguro?" por su
cuenta. Asi no vuelve a quedar una pantalla con otra ventana, sin los datos o con Enter confirmando un pago."""

import re
from pathlib import Path

import pytest

from app.ui.confirmacion import DialogoConfirmacion, resumen_cambio_de_estado

RAIZ_UI = Path(__file__).resolve().parents[2] / "app" / "ui"
# Las formas de abrir una pregunta de si o no sin pasar por el componente.
PROHIBIDO = re.compile(r"\.question\(|StandardButton\.(Yes|No|Ok|Cancel)\b|\.addButton\(|QDialogButtonBox\.(Yes|No)\b")


def test_ninguna_pantalla_abre_su_propia_confirmacion():
    ofensores = [
        f"{archivo.name}:{numero}"
        for archivo in sorted(RAIZ_UI.rglob("*.py"))
        if archivo.name != "confirmacion.py"
        for numero, linea in enumerate(archivo.read_text(encoding="utf-8").splitlines(), start=1)
        if PROHIBIDO.search(linea)
    ]

    assert ofensores == [], "Use confirmar_operacion() de app/ui/confirmacion.py"


@pytest.mark.parametrize("estado,verbo", [("ACTIVO", "Activar"), ("INACTIVO", "Desactivar")])
def test_cambiar_un_estado_dice_que_va_a_pasar_y_enter_cancela(qtbot, estado, verbo):
    ventana = DialogoConfirmacion(resumen_cambio_de_estado("proveedor", "Proveedor Uno", estado))
    qtbot.addWidget(ventana)

    assert ventana.windowTitle() == f"{verbo} proveedor"
    assert ventana.btn_confirmar.text().strip() == verbo
    assert ventana.btn_cancelar.isDefault()
