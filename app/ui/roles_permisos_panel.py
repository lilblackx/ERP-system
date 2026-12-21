"""Segunda pestaña del módulo Usuarios: gestión de roles y su matriz de permisos.
Backend ya completo (RolService/PermisoService, app/services/permisos.py) desde antes de
esta pantalla -- obtener_matriz_rol()/establecer_permisos_rol() ya devuelven/reciben
exactamente lo que necesita un checkbox-grid, esto solo lo pinta.

ADMIN es un caso especial: bypassa la matriz de permisos por completo (ver
require_permiso() en permisos.py), así que tildar/destildar sus casillas acá no tendría
ningún efecto real -- se deshabilita la edición para ese rol en vez de dejar tildar algo
que después no hace nada."""

import logging
from collections import defaultdict

import qtawesome as qta
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from app.db.models import Usuario
from app.services.permisos import PermisoDenegadoError, PermisoService, RolService
from app.ui.carga_asincrona import CargaAsincronaMixin
from app.ui.confirmacion import Resumen, confirmar_operacion
from app.ui.message_box import MessageBox
from app.ui.permisos_ui import MixinPermisos
from app.ui.styles import (
    BUTTON_PRIMARY_QSS,
    BUTTON_SECONDARY_QSS,
    COLOR_INFO_BG,
    COLOR_PRIMARY,
    COLOR_TEXT_DARK,
    COLOR_TEXT_MUTED,
    FlowLayout,
    aplicar_fondo_panel,
    aplicar_sombra,
    estilizar_tarjeta,
)

logger = logging.getLogger(__name__)


def _tarea_listar_roles(session, id_usuario: int) -> list[tuple[int, str]]:
    """Corre en un hilo aparte (ver carga_asincrona.py): (id, nombre) de cada rol."""
    return [(rol.id_rol, rol.nombre) for rol in RolService.listar_roles(session, id_usuario=id_usuario)]


def _tarea_matriz_rol(session, id_rol: int, id_usuario: int) -> list[dict]:
    """Corre en un hilo aparte (ver carga_asincrona.py): la matriz de permisos del rol."""
    return PermisoService.obtener_matriz_rol(session, id_rol, id_usuario=id_usuario)


class RolesPermisosPanel(CargaAsincronaMixin, MixinPermisos, QWidget):
    """Lista de roles a la izquierda + checkbox-grid de permisos del rol seleccionado a
    la derecha, agrupado por recurso (una fila de checkboxes por recurso, una casilla por
    acción disponible de ese recurso)."""

    recurso_permisos = "permisos"

    def __init__(self, session_factory, usuario: Usuario, parent=None):
        super().__init__(parent)
        self.session_factory = session_factory
        self.usuario = usuario
        self._rol_seleccionado_id: int | None = None
        self._checkboxes: dict[int, QCheckBox] = {}  # id_permiso -> checkbox
        aplicar_fondo_panel(self)
        self._setup_ui()

    def cargar(self) -> None:
        self._cargar_roles()

    # ── Construcción de la UI ─────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QHBoxLayout(self)
        # Margen chico pero no-cero: con 0 las tarjetas quedaban pegadas al borde de la
        # pestana (y entre si) sin lugar para pintar su sombra/borde redondeado --
        # aplicar_sombra() no tiene margen propio para expandirse, lo recorta el
        # contenedor padre (reportado por el usuario, 2026-08-27).
        root.setContentsMargins(4, 12, 4, 4)
        root.setSpacing(16)

        root.addWidget(self._make_card_roles())
        root.addWidget(self._make_card_matriz(), stretch=1)

    def _make_card_roles(self) -> QWidget:
        card = QWidget()
        card.setFixedWidth(260)
        estilizar_tarjeta(card, padding=0, radio=10)
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        titulo = QLabel("ROLES")
        titulo.setStyleSheet(
            f"font-size: 11px; font-weight: bold; color: {COLOR_PRIMARY}; letter-spacing: 0.8px; border: none;"
        )
        layout.addWidget(titulo)

        self.lista_roles = QListWidget()
        self.lista_roles.setStyleSheet(
            "QListWidget { border: none; font-size: 13px; }"
            "QListWidget::item { padding: 8px 6px; border-radius: 6px; }"
            f"QListWidget::item:selected {{ background-color: {COLOR_INFO_BG}; "
            f"color: {COLOR_PRIMARY}; font-weight: 600; }}"
        )
        self.lista_roles.currentItemChanged.connect(self._on_rol_seleccionado)
        layout.addWidget(self.lista_roles, stretch=1)

        botones = QHBoxLayout()
        botones.setSpacing(6)
        self.btn_nuevo_rol = QPushButton()
        self.btn_nuevo_rol.setIcon(qta.icon("fa5s.plus", color=COLOR_TEXT_DARK))
        self.btn_nuevo_rol.setToolTip("Nuevo rol")
        self.btn_nuevo_rol.setStyleSheet(BUTTON_SECONDARY_QSS)
        self.btn_nuevo_rol.clicked.connect(self.nuevo_rol)

        self.btn_editar_rol = QPushButton()
        self.btn_editar_rol.setIcon(qta.icon("fa5s.edit", color=COLOR_TEXT_DARK))
        self.btn_editar_rol.setToolTip("Editar nombre/descripción")
        self.btn_editar_rol.setStyleSheet(BUTTON_SECONDARY_QSS)
        self.btn_editar_rol.clicked.connect(self.editar_rol)

        self.btn_eliminar_rol = QPushButton()
        self.btn_eliminar_rol.setIcon(qta.icon("fa5s.trash-alt", color=COLOR_TEXT_DARK))
        self.btn_eliminar_rol.setToolTip("Eliminar rol")
        self.btn_eliminar_rol.setStyleSheet(BUTTON_SECONDARY_QSS)
        self.btn_eliminar_rol.clicked.connect(self.eliminar_rol)

        if self._puede("crear"):
            botones.addWidget(self.btn_nuevo_rol)
        if self._puede("editar"):
            botones.addWidget(self.btn_editar_rol)
        if self._puede("eliminar"):
            botones.addWidget(self.btn_eliminar_rol)
        layout.addLayout(botones)
        return card

    def _make_card_matriz(self) -> QWidget:
        card = QWidget()
        estilizar_tarjeta(card, padding=0, radio=10)
        aplicar_sombra(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.lbl_titulo_matriz = QLabel("Seleccione un rol")
        self.lbl_titulo_matriz.setStyleSheet(
            f"font-size: 14px; font-weight: bold; color: {COLOR_TEXT_DARK}; border: none;"
        )
        header.addWidget(self.lbl_titulo_matriz)
        header.addStretch()

        self.btn_guardar_matriz = QPushButton("Guardar permisos")
        self.btn_guardar_matriz.setIcon(qta.icon("fa5s.save", color="white"))
        self.btn_guardar_matriz.setStyleSheet(BUTTON_PRIMARY_QSS)
        self.btn_guardar_matriz.clicked.connect(self.guardar_matriz)
        self.btn_guardar_matriz.setEnabled(False)
        if self._puede("editar"):
            header.addWidget(self.btn_guardar_matriz)
        layout.addLayout(header)

        self.lbl_aviso_admin = QLabel(
            "ADMIN tiene acceso total al sistema y no usa esta matriz -- siempre bypassa "
            "cualquier chequeo de permisos, tildar/destildar acá no cambiaría nada."
        )
        self.lbl_aviso_admin.setWordWrap(True)
        self.lbl_aviso_admin.setStyleSheet(f"font-size: 12px; color: {COLOR_TEXT_MUTED}; border: none;")
        self.lbl_aviso_admin.hide()
        layout.addWidget(self.lbl_aviso_admin)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent; border: none;")

        self._matriz_content = QWidget()
        self._matriz_content.setStyleSheet("background: transparent;")
        self._matriz_layout = QVBoxLayout(self._matriz_content)
        self._matriz_layout.setContentsMargins(0, 4, 0, 0)
        self._matriz_layout.setSpacing(10)
        self._matriz_layout.addSpacerItem(QSpacerItem(1, 1, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding))

        scroll.setWidget(self._matriz_content)
        layout.addWidget(scroll, stretch=1)
        return card

    # ── Roles ──────────────────────────────────────────────────────────────

    def _cargar_roles(self) -> None:
        # La consulta corre en un hilo aparte (ver carga_asincrona.py); aqui solo se pinta el resultado.
        self.cargar_async(
            "roles",
            _tarea_listar_roles,
            self._mostrar_roles,
            texto_error="No se pudo cargar la lista de roles.",
            texto_sin_permiso="No tienes permiso para consultar roles y permisos.",
            id_usuario=self.usuario.id_usuario,
        )

    def _mostrar_roles(self, roles: list[tuple[int, str]]) -> None:
        id_previo = self._rol_seleccionado_id
        self.lista_roles.blockSignals(True)
        self.lista_roles.clear()
        for id_rol, nombre in roles:
            item = QListWidgetItem(nombre)
            item.setData(Qt.ItemDataRole.UserRole, id_rol)
            self.lista_roles.addItem(item)
            if id_rol == id_previo:
                self.lista_roles.setCurrentItem(item)
        self.lista_roles.blockSignals(False)
        if self.lista_roles.currentItem() is None and self.lista_roles.count() > 0:
            self.lista_roles.setCurrentRow(0)
        elif self.lista_roles.count() == 0:
            self._rol_seleccionado_id = None
            self._render_matriz([], None)

    def _on_rol_seleccionado(self, actual: QListWidgetItem | None, _anterior) -> None:
        if actual is None:
            self._rol_seleccionado_id = None
            self._render_matriz([], None)
            return
        id_rol = actual.data(Qt.ItemDataRole.UserRole)
        self._rol_seleccionado_id = id_rol
        self._cargar_matriz(id_rol, actual.text())

    def nuevo_rol(self) -> None:
        if not self._exigir_permiso("crear", "No tienes permiso para crear roles."):
            return
        nombre, ok = QInputDialog.getText(self, "Nuevo rol", "Nombre del rol:")
        nombre = nombre.strip().upper()
        if not ok or not nombre:
            return
        descripcion, _ok_desc = QInputDialog.getText(self, "Nuevo rol", "Descripción (opcional):")

        session = self.session_factory()
        try:
            RolService.crear_rol(
                session,
                nombre=nombre,
                descripcion=descripcion.strip() or None,
                id_usuario=self.usuario.id_usuario,
            )
            self._cargar_roles()
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "No se pudo crear el rol", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para crear roles.")
        except Exception:
            session.rollback()
            logger.exception("Fallo al crear el rol")
            MessageBox.critical(self, "Error", "No se pudo crear el rol.")
        finally:
            session.close()

    def editar_rol(self) -> None:
        if not self._exigir_permiso("editar", "No tienes permiso para editar roles."):
            return
        item = self.lista_roles.currentItem()
        if item is None:
            MessageBox.information(self, "Selección requerida", "Selecciona un rol de la lista.")
            return
        id_rol = item.data(Qt.ItemDataRole.UserRole)

        nombre, ok = QInputDialog.getText(self, "Editar rol", "Nombre del rol:", text=item.text())
        nombre = nombre.strip().upper()
        if not ok or not nombre:
            return

        session = self.session_factory()
        try:
            RolService.actualizar_rol(session, id_rol, id_usuario=self.usuario.id_usuario, nombre=nombre)
            self._cargar_roles()
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "No se pudo editar el rol", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para editar roles.")
        except Exception:
            session.rollback()
            logger.exception("Fallo al editar el rol %s", id_rol)
            MessageBox.critical(self, "Error", "No se pudo editar el rol.")
        finally:
            session.close()

    def eliminar_rol(self) -> None:
        if not self._exigir_permiso("eliminar", "No tienes permiso para eliminar roles."):
            return
        item = self.lista_roles.currentItem()
        if item is None:
            MessageBox.information(self, "Selección requerida", "Selecciona un rol de la lista.")
            return
        id_rol = item.data(Qt.ItemDataRole.UserRole)
        nombre = item.text()

        if not confirmar_operacion(
            self,
            Resumen(
                "Eliminar rol",
                "Eliminar rol",
                subtitulo=f"Rol {nombre}",
                icono="fa5s.trash-alt",
                mensaje=f"¿Eliminar el rol '{nombre}'?",
                aviso="No se puede deshacer.",
                peligro=True,
            ),
        ):
            return

        session = self.session_factory()
        try:
            RolService.eliminar_rol(session, id_rol, id_usuario=self.usuario.id_usuario)
            self._rol_seleccionado_id = None
            self._cargar_roles()
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "No se pudo eliminar el rol", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(self, "Sin permiso", "No tienes permiso para eliminar roles.")
        except Exception:
            session.rollback()
            logger.exception("Fallo al eliminar el rol %s", id_rol)
            MessageBox.critical(self, "Error", "No se pudo eliminar el rol.")
        finally:
            session.close()

    # ── Matriz de permisos ────────────────────────────────────────────────

    def _cargar_matriz(self, id_rol: int, nombre_rol: str) -> None:
        # En un hilo aparte; si el usuario cambia de rol antes de que llegue, la respuesta vieja se descarta.
        self.cargar_async(
            "matriz",
            _tarea_matriz_rol,
            lambda matriz: self._render_matriz(matriz, nombre_rol),
            texto_error="No se pudo cargar la matriz de permisos.",
            texto_sin_permiso="No tienes permiso para consultar la matriz de permisos.",
            id_rol=id_rol,
            id_usuario=self.usuario.id_usuario,
        )

    def _limpiar_matriz(self) -> None:
        self._checkboxes.clear()
        while self._matriz_layout.count() > 1:  # el ultimo item es el spacer final
            item = self._matriz_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _render_matriz(self, matriz: list[dict], nombre_rol: str | None) -> None:
        self._limpiar_matriz()
        es_admin = nombre_rol == "ADMIN"
        self.lbl_titulo_matriz.setText(f"Permisos de {nombre_rol}" if nombre_rol else "Seleccione un rol")
        self.lbl_aviso_admin.setVisible(es_admin)
        self.btn_guardar_matriz.setEnabled(bool(matriz) and not es_admin)

        por_recurso: dict[str, list[dict]] = defaultdict(list)
        for permiso in matriz:
            por_recurso[permiso["recurso"]].append(permiso)

        for recurso in sorted(por_recurso):
            bloque = QWidget()
            bloque.setStyleSheet("background: transparent;")
            bloque_layout = QVBoxLayout(bloque)
            bloque_layout.setContentsMargins(0, 0, 0, 6)
            bloque_layout.setSpacing(4)

            lbl_recurso = QLabel(recurso.replace("_", " ").capitalize())
            lbl_recurso.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {COLOR_TEXT_DARK}; border: none;")
            bloque_layout.addWidget(lbl_recurso)

            # FlowLayout en vez de una fila de ancho fijo (QGridLayout): un recurso como
            # 'compras' ya tiene 8 acciones (incluidas las del flujo de OC, con nombres
            # largos como 'autorizar_enmienda_oc') -- una sola fila se salia del panel y
            # forzaba scroll horizontal de toda la pantalla (auditoria de Roles/Permisos,
            # 2026-08-28). Con esto el grupo de checkboxes ocupa las lineas que necesite.
            checks_widget = QWidget()
            checks_widget.setStyleSheet("background: transparent;")
            checks_layout = FlowLayout(checks_widget, spacing=14)

            for permiso in sorted(por_recurso[recurso], key=lambda p: p["accion"]):
                # .replace("_", " ") antes de .capitalize(): sin esto una accion granular
                # como 'autorizar_enmienda_oc' se mostraba literal, guion bajo incluido
                # ("Autorizar_enmienda_oc") -- el label del recurso, arriba, ya lo hacia
                # bien, a esta le faltaba el mismo tratamiento.
                chk = QCheckBox(permiso["accion"].replace("_", " ").capitalize())
                chk.setChecked(permiso["asignado"])
                chk.setEnabled(not es_admin)
                chk.setToolTip(permiso["descripcion"] or "")
                chk.setStyleSheet("font-size: 12px; border: none;")
                chk.setProperty("asignado_al_cargar", bool(permiso["asignado"]))
                self._checkboxes[permiso["id_permiso"]] = chk
                checks_layout.addWidget(chk)

            bloque_layout.addWidget(checks_widget)
            self._matriz_layout.insertWidget(self._matriz_layout.count() - 1, bloque)

    def _confirmar_cambio_de_permisos(self) -> bool:
        casillas = list(self._checkboxes.values())
        agregados = sum(1 for c in casillas if c.isChecked() and not c.property("asignado_al_cargar"))
        quitados = sum(1 for c in casillas if not c.isChecked() and c.property("asignado_al_cargar"))
        return confirmar_operacion(
            self,
            Resumen(
                "Confirmar cambio de permisos",
                "Guardar permisos",
                subtitulo=f"Rol {self.lbl_titulo_matriz.text().removeprefix('Permisos de ')}",
                icono="fa5s.user-shield",
                datos=[("Permisos que se activan", agregados), ("Permisos que se quitan", quitados)],
                aviso="El cambio afecta a todos los usuarios con este rol.",
            ),
        )

    def guardar_matriz(self) -> None:
        if not self._exigir_permiso("editar", "No tienes permiso para modificar los permisos de un rol."):
            return
        if self._rol_seleccionado_id is None:
            return
        ids_marcados = [id_permiso for id_permiso, chk in self._checkboxes.items() if chk.isChecked()]

        if not self._confirmar_cambio_de_permisos():
            return

        session = self.session_factory()
        try:
            PermisoService.establecer_permisos_rol(
                session,
                self._rol_seleccionado_id,
                ids_marcados,
                id_usuario=self.usuario.id_usuario,
            )
            MessageBox.information(
                self,
                "Permisos guardados",
                "La matriz de permisos se actualizó correctamente.",
            )
        except ValueError as exc:
            session.rollback()
            MessageBox.warning(self, "No se pudo guardar", str(exc))
        except PermisoDenegadoError:
            session.rollback()
            MessageBox.warning(
                self,
                "Sin permiso",
                "No tienes permiso para editar la matriz de permisos.",
            )
        except Exception:
            session.rollback()
            logger.exception(
                "Fallo al guardar la matriz de permisos del rol %s",
                self._rol_seleccionado_id,
            )
            MessageBox.critical(self, "Error", "No se pudo guardar la matriz de permisos.")
        finally:
            session.close()
