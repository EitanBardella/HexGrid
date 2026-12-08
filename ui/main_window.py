"""Ventana principal: barra lateral de navegación + pila de vistas + ayuda y temas."""
from __future__ import annotations

import logging
import os
import time

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import __version__, logs, themes
from ui import icons, workers
from ui.theme import ThemeManager
from ui.tools import SECTIONS, TOOLS
from ui.views.compare_view import CompareView
from ui.views.compress_view import CompressView
from ui.views.crop_view import CropView
from ui.views.extract_view import ExtractView
from ui.views.img_pdf_view import ImgPdfView
from ui.views.manual_view import ManualView
from ui.views.md_pdf_view import MdPdfView
from ui.views.merge_view import MergeView
from ui.views.ocr_view import OcrView
from ui.views.office_view import OfficeView
from ui.views.organize_view import OrganizeView
from ui.views.pipelines_view import PipelinesView
from ui.views.redact_view import RedactView
from ui.views.sanitize_view import SanitizeView
from ui.views.repair_view import RepairView
from ui.views.forms_view import FormsView
from ui.views.security_view import SecurityView
from ui.views.sign_view import SignView
from ui.views.split_view import SplitView
from ui.views.stamp_view import StampView
from ui.views.study_scan_view import StudyScanView
from ui.widgets.first_run_dialog import FirstRunDialog
from ui.widgets.hexgrid_logo import HexGridLogo
from ui.widgets.theme_ornament import ThemeOrnament
from ui.widgets.welcome_dialog import WelcomeDialog
from ui.widgets.no_wheel_combo import NoWheelComboBox

VIEW_CLASSES = {
    "merge": MergeView,
    "split": SplitView,
    "organize": OrganizeView,
    "compress": CompressView,
    "sign": SignView,
    "security": SecurityView,
    "sanitize": SanitizeView,
    "repair": RepairView,
    "forms": FormsView,
    "stamp": StampView,
    "imgpdf": ImgPdfView,
    "ocr": OcrView,
    "extract": ExtractView,
    "crop": CropView,
    "redact": RedactView,
    "compare": CompareView,
    "office": OfficeView,
    "study": StudyScanView,
    "md_pdf": MdPdfView,
    "pipelines": PipelinesView,
}


class CurrentPageStack(QStackedWidget):
    """QStackedWidget que pide como tamaño mínimo el de la página visible (no el de la más ancha de todas).

    Así, en una ventana chica sólo aparece el scroll cuando la herramienta abierta de verdad lo necesita.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.currentChanged.connect(lambda _i: self.updateGeometry())

    def minimumSizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def sizeHint(self) -> QSize:
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()


class LazyViews(dict):
    """Vistas de herramientas creadas recién la primera vez que se piden (`views[key]`).

    Construir las 20 al arrancar demoraba la apertura varios segundos; ahora sólo se paga la que se abre.
    `on_create(key, view)` coloca cada vista nueva en la pila y conecta sus señales.
    """

    def __init__(self, on_create) -> None:
        super().__init__()
        self._on_create = on_create

    def __missing__(self, key: str):
        view = VIEW_CLASSES[key]()
        self[key] = view
        self._on_create(key, view)
        return view


class MainWindow(QMainWindow):
    SIDEBAR_BASE_WIDTH = 285  # con 20 herramientas: el nombre de tema más largo («Cyberpunk Street») entra entero
    INITIAL_SIZE = (1480, 1060)
    INITIAL_FRACTION = (0.90, 0.88)  # tamaño inicial: máximo este porcentaje del ancho / alto útil de la pantalla
    SCREEN_FRACTION = 0.97  # al crecer (p. ej. con «Texto extra grande») tampoco pasa de este porcentaje
    COMPACT_BELOW_HEIGHT = 880  # con menos alto útil que esto, la barra lateral usa ítems más compactos

    def __init__(self, theme_manager: ThemeManager | None = None) -> None:
        super().__init__()
        self.theme_manager = theme_manager
        self.setWindowTitle("HexGrid")
        self._screen_hooked = False
        self._welcome: WelcomeDialog | None = None

        self.stack = CurrentPageStack()
        self.view_by_key = LazyViews(self._place_view)
        self.manual = ManualView()
        self.manual.open_tool_requested.connect(self.show_tool)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        self.sidebar = sidebar
        sidebar.setFixedWidth(self.SIDEBAR_BASE_WIDTH)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 20, 16, 14)
        side.setSpacing(6)

        mark = HexGridLogo(38)
        brand = QLabel("HexGrid")
        brand.setObjectName("brand")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(mark)
        head.addWidget(brand, 1)
        side.addLayout(head)
        self.ornament = ThemeOrnament()  # rama de sakura / HUD según el tema (oculto en los demás)
        side.addWidget(self.ornament)
        side.addSpacing(12)

        # Navegación por categorías, con scroll vertical si la ventana es baja
        nav_holder = QWidget()
        nav_holder.setObjectName("navContainer")
        nav = QVBoxLayout(nav_holder)
        nav.setContentsMargins(0, 0, 4, 0)
        nav.setSpacing(1)
        self._nav_layout = nav
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.index_by_key: dict[str, int] = {}
        index = 0
        for s_i, (section, tools) in enumerate(SECTIONS):
            title = QLabel(section.upper())
            title.setObjectName("sectionTitle")
            title.setContentsMargins(6, 0 if s_i == 0 else 4, 0, 0)
            nav.addWidget(title)
            for key, label, icon_name in tools:
                self.index_by_key[key] = index
                self.stack.addWidget(QWidget())  # lugar reservado: la vista real se crea al abrirla
                btn = self._nav_button(label, icon_name)
                btn.setChecked(index == 0)
                self.nav_group.addButton(btn, index)
                nav.addWidget(btn)
                index += 1
        nav.addStretch(1)

        # La página del manual es la última de la pila; su botón comparte el grupo (así «des-selecciona» las herramientas)
        self.manual_index = index
        self.stack.addWidget(self.manual)
        self._key_by_index = {i: k for k, i in self.index_by_key.items()}
        self.nav_group.idClicked.connect(self._on_nav_clicked)

        scroll = QScrollArea()
        scroll.setObjectName("sidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)  # lista de herramientas: scroll vertical limpio
        scroll.setWidget(nav_holder)
        scroll.viewport().setAutoFillBackground(False)
        side.addWidget(scroll, 1)

        # Pie: tema, ayuda y versión
        self.theme_combo = NoWheelComboBox()
        self.theme_combo.setObjectName("themeCombo")
        self.theme_combo.addItems(themes.THEME_NAMES)
        start = theme_manager.current.name if theme_manager is not None else themes.load_config()["theme"]
        self.theme_combo.setCurrentText(start)
        self.theme_combo.currentTextChanged.connect(self._on_theme_selected)
        theme_label = QLabel("Tema:")
        theme_label.setObjectName("themeLabel")
        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        theme_row.addWidget(theme_label)
        theme_row.addWidget(self.theme_combo, 1)
        side.addLayout(theme_row)

        side.addSpacing(4)
        self.big_check = QCheckBox("Texto extra grande")
        self.big_check.setToolTip("Agranda todavía más el texto de toda la aplicación (accesibilidad)")
        cfg = themes.load_config()
        start_big = theme_manager.xl_text if theme_manager is not None else cfg["xl_text"]
        self.big_check.setChecked(start_big)
        self.big_check.toggled.connect(self._on_appearance_changed)
        side.addWidget(self.big_check)
        self._update_sidebar_width(start_big)

        self.help_btn = self._nav_button("Ayuda / Manual", "help")
        self.help_btn.setToolTip("Manual de usuario (F1)")
        self.nav_group.addButton(self.help_btn, self.manual_index)
        side.addWidget(self.help_btn)

        footer = QLabel(f"v{__version__} · Procesamiento 100 % local")
        footer.setObjectName("sidebarFooter")
        side.addWidget(footer)

        central = QWidget()
        central.setObjectName("root")
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(sidebar)
        # Las vistas van dentro de un área con scroll: en notebooks (ventana más chica que lo que pide una vista) se
        # desplaza en lugar de recortarse.
        self.view_scroll = QScrollArea()
        self.view_scroll.setObjectName("viewScroll")
        self.view_scroll.setWidgetResizable(True)
        self.view_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.view_scroll.viewport().setAutoFillBackground(False)
        self.view_scroll.setStyleSheet("QScrollArea#viewScroll { background: transparent; border: none; }")
        self.view_scroll.setWidget(self.stack)
        layout.addWidget(self.view_scroll, 1)
        self.setCentralWidget(central)

        self.show_tool(TOOLS[0][0])  # sólo la primera herramienta se crea al arrancar
        self._apply_geometry(self._available_geometry(), initial=True)
        QShortcut(QKeySequence("F1"), self, activated=lambda: self.show_manual())
        if theme_manager is not None:
            theme_manager.changed.connect(self._on_theme_changed)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _nav_button(label: str, icon_name: str) -> QPushButton:
        btn = QPushButton(f"  {label}")
        btn.setObjectName("navButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setIcon(icons.icon(icon_name, "sidebar_muted", "sidebar_active_text"))
        btn.setIconSize(QSize(20, 20))
        return btn

    # --------------------------------------------------------------- navegación
    @property
    def views(self) -> list:
        """Vistas ya creadas (las que nunca se abrieron no tienen nada que actualizar ni cerrar)."""
        return list(self.view_by_key.values())

    def _place_view(self, key: str, view) -> None:
        index = self.index_by_key[key]
        placeholder = self.stack.widget(index)
        current = self.stack.currentIndex()
        self.stack.blockSignals(True)
        self.stack.insertWidget(index, view)
        self.stack.removeWidget(placeholder)
        self.stack.setCurrentIndex(current)
        self.stack.blockSignals(False)
        placeholder.deleteLater()
        self.stack.updateGeometry()
        view.open_in_tool.connect(self.open_in_tool)

    def _on_nav_clicked(self, index: int) -> None:
        key = self._key_by_index.get(index)
        if key is None:
            self.stack.setCurrentIndex(index)  # Ayuda / Manual
        else:
            self.show_tool(key)

    def show_tool(self, key: str) -> None:
        self.view_by_key[key]  # noqa: B018 - la crea si todavía no existe
        index = self.index_by_key[key]
        self.nav_group.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)

    def show_manual(self, section: str | None = None) -> None:
        self.help_btn.setChecked(True)
        self.stack.setCurrentIndex(self.manual_index)
        self.manual.show_section(section)

    def open_in_tool(self, key: str, path: str) -> None:
        """Encadenado: abre `path` en otra herramienta y la muestra."""
        self.show_tool(key)
        self.view_by_key[key].load_path(path)

    # -------------------------------------------------------------------- apariencia
    def _apply_geometry(self, avail, initial: bool = False) -> None:
        """Adapta la ventana a la pantalla (área útil: ya descuenta la barra de tareas y respeta la escala DPI).

        Tamaño inicial: min(1460, 90 % del ancho) × min(1010, 88 % del alto), centrado. El mínimo baja a 960 × 620
        (o al 65 % de la pantalla si ésta es más chica) para poder achicarla libremente en notebooks.
        """
        self._avail = avail
        self.setMinimumSize(min(960, int(avail.width() * 0.65)), min(620, int(avail.height() * 0.65)))
        width = min(self.INITIAL_SIZE[0], int(avail.width() * self.INITIAL_FRACTION[0]))
        height = min(self.INITIAL_SIZE[1], int(avail.height() * self.INITIAL_FRACTION[1]))
        # al cambiar de monitor sólo se reubica si la ventana ya no entra (no se la mueve si el usuario la acomodó)
        if initial or self.width() > avail.width() or self.height() > avail.height():
            self.resize(width, height)
            self.move(avail.x() + (avail.width() - width) // 2, avail.y() + (avail.height() - height) // 2)
        self._update_compact_sidebar()

    def _equalize_nav_heights(self) -> None:
        """Todas las filas de la barra lateral con el mismo alto.

        Las que llevan flechas (Imágenes ↔ PDF, Office ↔ PDF, Markdown → PDF) salían más altas: la flecha se dibuja con
        otra fuente de interlineado mayor. Se toma el alto natural de una fila sin flecha para todas.
        """
        buttons = self.nav_group.buttons()
        for b in buttons:
            b.setMinimumHeight(0)
            b.setMaximumHeight(16777215)
        height = min(b.sizeHint().height() for b in buttons)
        for b in buttons:
            b.setFixedHeight(height)

    def _update_compact_sidebar(self) -> None:
        """Pantallas de poco alto (< 880 px útiles) o «Texto extra grande»: ítems de la barra lateral más compactos."""
        compact = self._avail.height() < self.COMPACT_BELOW_HEIGHT or self.big_check.isChecked()
        if self.sidebar.property("compact") == compact:
            return
        self.sidebar.setProperty("compact", compact)
        self._nav_layout.setSpacing(0 if compact else 1)
        for w in [self.sidebar, *self.sidebar.findChildren(QWidget)]:
            w.style().unpolish(w)
            w.style().polish(w)
        QTimer.singleShot(0, self._equalize_nav_heights)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_fitted_once", False):  # primer inicio: que las herramientas entren sin scroll si la pantalla alcanza
            self._fitted_once = True
            self._equalize_nav_heights()
            QTimer.singleShot(150, self._fit_initial)
        if not self._screen_hooked and self.windowHandle() is not None:  # monitor distinto → se vuelve a adaptar
            self._screen_hooked = True
            self.windowHandle().screenChanged.connect(lambda screen: self._apply_geometry(screen.availableGeometry()))

    @staticmethod
    def _available_geometry():
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def _fit_initial(self) -> None:
        """Al abrir, agranda el alto lo justo para que toda la barra lateral se vea (dentro de los límites de la pantalla)
        y deja la ventana completa dentro del área útil."""
        self._fit_window_to_sidebar(0)
        if self.isMaximized() or self.isFullScreen():
            return
        avail = self._available_geometry()
        x = min(max(self.x(), avail.x()), max(avail.x(), avail.right() - self.width()))
        y = min(max(self.y(), avail.y()), max(avail.y(), avail.bottom() - self.height()))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _fit_window_to_sidebar(self, extra_width: int = 0) -> None:
        """Acompaña el crecimiento de la barra lateral: más ancho (lo que ganó la barra) y el alto justo para que las
        herramientas entren sin scroll, siempre dentro de los límites de la pantalla."""
        if self.isMaximized() or self.isFullScreen():
            return
        avail = self._available_geometry()
        scroll = self.sidebar.findChild(QScrollArea, "sidebarScroll")
        need = scroll.verticalScrollBar().maximum() if scroll is not None else 0
        width = min(self.width() + extra_width, int(avail.width() * self.SCREEN_FRACTION))
        height = min(self.height() + (need + 4 if need > 0 else 0), int(avail.height() * self.SCREEN_FRACTION))
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)

    def _update_sidebar_width(self, big: bool) -> None:
        self.sidebar.setFixedWidth(int(self.SIDEBAR_BASE_WIDTH * (1.14 if big else 1.0)))

    def _on_appearance_changed(self, *_args) -> None:
        big = self.big_check.isChecked()
        before = self.sidebar.width()
        self._update_sidebar_width(big)
        grew = max(0, self.sidebar.width() - before)
        if self.theme_manager is not None:
            self.theme_manager.set_appearance(big)
            self._update_compact_sidebar()
            QTimer.singleShot(0, self._relayout_views)  # los botones recalculan su ancho con la letra nueva
            QTimer.singleShot(0, self._equalize_nav_heights)
            QTimer.singleShot(120, lambda: self._fit_window_to_sidebar(grew))  # ya con la letra aplicada, se mide el scroll lateral

    def _relayout_views(self) -> None:
        for view in self.views:
            view.updateGeometry()
            if view.layout() is not None:
                view.layout().invalidate()
                view.layout().activate()

    # -------------------------------------------------------------------- temas
    def _on_theme_selected(self, name: str) -> None:
        if self.theme_manager is not None:
            self.theme_manager.apply(name)

    def _on_theme_changed(self, theme) -> None:
        if self.theme_combo.currentText() != theme.name:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentText(theme.name)
            self.theme_combo.blockSignals(False)
        for view in self.views:
            view.on_theme_changed(theme)
        QTimer.singleShot(0, lambda: self.manual.on_theme_changed(theme))  # el índice del manual se ajusta a la letra

    # --------------------------------------------------------- primer inicio
    def maybe_show_welcome(self, force: bool = False):
        """Primer inicio: bienvenida con el botón de acceso directo y, después, el recorrido rápido.

        Con `force` se abre sólo el recorrido (aunque ya se haya visto).
        """
        cfg = themes.load_config()
        if not force and not cfg["welcome_shown"]:
            dlg = FirstRunDialog(self)
            dlg.finished.connect(self._on_first_run_finished)
            self._first_run = dlg
            dlg.open()
            return dlg
        if not force and cfg["first_run_done"]:
            return None
        dlg = WelcomeDialog(self)
        dlg.finished_with.connect(self._on_welcome_finished)
        self._welcome = dlg
        dlg.open()
        return dlg

    def _on_first_run_finished(self, _result: int) -> None:
        """«Continuar» (o cerrar la ventana): no vuelve a aparecer. Después sigue el recorrido, si todavía no se vio."""
        try:
            themes.save_config(welcome_shown=True)
        except OSError:
            pass
        self._first_run = None
        self.maybe_show_welcome()

    def _on_welcome_finished(self, action: str) -> None:
        try:
            themes.save_config(first_run_done=True)
        except OSError:
            pass
        self._welcome = None
        if action == "manual":
            self.show_manual()

    # ------------------------------------------------------------------ cierre
    STOP_POLL_MS = 100
    STOP_DEADLINE_S = 300  # más que el límite de LibreOffice (240 s): sólo se llega acá si algo quedó colgado

    def closeEvent(self, event) -> None:
        """Cierre sin congelar la interfaz.

        Sin procesos en curso se cierra al instante. Si hay alguno, se pregunta; al confirmar se pide la cancelación,
        la ventana desaparece enseguida y la aplicación termina sola cuando los hilos se detienen.
        """
        if getattr(self, "_shutdown_done", False):
            super().closeEvent(event)
            return
        running = workers.running_workers()
        if getattr(self, "_stopping", False):  # ya se está cerrando: se espera a los hilos en segundo plano
            event.ignore()
            return
        if running:
            event.ignore()
            answer = QMessageBox.question(
                self, "Hay un proceso en curso",
                "Todavía hay un proceso trabajando. Si salís ahora se cancela y su resultado no se guarda.\n\n"
                "¿Cancelar el proceso y salir?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._begin_stop()
            return
        self._finish_shutdown()
        super().closeEvent(event)

    def _begin_stop(self) -> None:
        self._stopping = True
        logs.get().info("Cierre con %d proceso(s) en curso: se cancelan", len(workers.running_workers()))
        for view in self.views:
            view.request_stop()
        for w in workers.running_workers():
            w.requestInterruption()
        QApplication.setQuitOnLastWindowClosed(False)  # la ventana se oculta, pero la app sigue hasta que terminen
        self.hide()
        self._stop_deadline = time.monotonic() + self.STOP_DEADLINE_S
        self._stop_timer = QTimer(self)
        self._stop_timer.timeout.connect(self._poll_stop)
        self._stop_timer.start(self.STOP_POLL_MS)

    def _poll_stop(self) -> None:
        pending = workers.running_workers()
        if pending and time.monotonic() < self._stop_deadline:
            for w in pending:  # también los que una vista haya lanzado al recibir la cancelación del anterior
                w.requestInterruption()
            return
        self._stop_timer.stop()
        if pending:  # un proceso externo (Office/LibreOffice) no respondió: se sale igual, dejando constancia
            logs.get().error("%d proceso(s) no se detuvieron a tiempo: salida forzada", len(pending))
            logging.shutdown()
            os._exit(1)
        self._finish_shutdown()
        QApplication.quit()

    def _finish_shutdown(self) -> None:
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        for view in self.views:  # ya sin hilos corriendo: cada vista libera sus documentos al instante
            try:
                view.shutdown()
            except Exception:  # noqa: BLE001 - una vista con problemas no debe impedir cerrar las demás
                logs.get().exception("Error al cerrar la vista %s", type(view).__name__)
