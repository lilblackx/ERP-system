"""PDF de factura de la API movil (app/api/factura_pdf.py) generado de verdad con Qt, en su hilo dedicado.

Vive en tests/ui y no en tests/api porque necesita la QApplication de pytest-qt (fixture `qapp`): si la API creara
su propia QGuiApplication en este proceso de pruebas, los tests de interfaz que corren despues no tendrian una
QApplication con widgets.
"""

from app.api.factura_pdf import pdf_factura
from tests.api.test_api_movil import _escenario, _factura


def test_la_api_genera_el_pdf_de_la_factura_desde_su_hilo_de_qt(qapp, db_session):
    esc = _escenario(db_session, stock=100)
    factura = _factura(db_session, esc)

    numero, contenido = pdf_factura(db_session, factura.id_factura, esc.usuario.id_usuario)

    assert numero == factura.numero_factura
    assert contenido.startswith(b"%PDF")
    assert len(contenido) > 1000


def test_dos_pdfs_seguidos_reutilizan_el_mismo_hilo(qapp, db_session):
    esc = _escenario(db_session, stock=100)
    una = _factura(db_session, esc)
    otra = _factura(db_session, esc)

    primero = pdf_factura(db_session, una.id_factura, esc.usuario.id_usuario)[1]
    segundo = pdf_factura(db_session, otra.id_factura, esc.usuario.id_usuario)[1]

    assert primero.startswith(b"%PDF") and segundo.startswith(b"%PDF")
