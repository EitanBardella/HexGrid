"""Herramienta «Recetas»: construí secuencias de pasos y ejecutalas de un clic sobre uno o varios archivos."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core import md_pdf, pipelines
from core.pdf_engine import format_size
from core.pipelines import STEP_DEFS, Param, Recipe, Step
from ui import icons
from ui.text import plural
from ui.views.base import BaseView
from ui.widgets.drop_zone import DropZone
from ui.widgets.no_wheel_combo import NoWheelComboBox
from ui.widgets.themed_progress import ThemedProgressBar
from ui.workers import RecipeWorker

STEP_ROLE = Qt.ItemDataRole.UserRole
PATH_ROLE = Qt.ItemDataRole.UserRole
ACCEPTED = (".pdf", ".md", ".markdown", ".txt")
FILE_FILTER = "PDF y Markdown (*.pdf *.md *.markdown *.txt)"


class _NoWheelDouble(QDoubleSpinBox):
    def wheelEvent(self, event) -> None:
        event.ignore()


class _NoWheelInt(QSpinBox):
    def wheelEvent(self, event) -> None:
        event.ignore()


class PipelinesView(BaseView):
    tool_key = "pipelines"

    def __init__(self, parent=None) -> None:
        super().__init__(
            "Recetas (pipelines)",
            "Encadená pasos —unir, limpiar, comprimir, sanitizar…— y ejecutalos de un clic sobre uno o varios archivos.",
            parent,
        )
        self._recipes: list[Recipe] = pipelines.load_recipes()
        self._cur = -1
        self._building = False
        self._worker: RecipeWorker | None = None
        self._open_dir: str | None = None

        self.root.addLayout(self._build_recipe_bar())
        self.root.addWidget(self._build_editor(), 1)
        self.root.addLayout(self._build_run_area())

        self.progress = ThemedProgressBar()
        self.progress.setVisible(False)
        self.root.addWidget(self.progress)
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.open_btn = QPushButton("Mostrar en carpeta")
        self.open_btn.setIcon(icons.icon("folder", "#e2e8f0"))
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel)
        self.run_btn = QPushButton("Ejecutar receta")
        self.run_btn.setObjectName("primary")
        self.run_btn.setIcon(icons.icon("workflow", "#ffffff"))
        self.run_btn.clicked.connect(self._start)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.open_btn)
        foot.addWidget(self.chain_btn)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.run_btn)
        self.root.addLayout(foot)

        self._fill_recipe_combo(0)
        self._refresh()

    # ================================================================== construcción
    def _build_recipe_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(8)
        label = QLabel("Receta:")
        label.setObjectName("summary")
        self.recipe_combo = NoWheelComboBox()
        self.recipe_combo.setMinimumContentsLength(16)
        self.recipe_combo.setSizeAdjustPolicy(NoWheelComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipe_combo.activated.connect(self._on_recipe_chosen)
        self.new_btn = QPushButton("Nueva")
        self.new_btn.setIcon(icons.icon("plus", "#e2e8f0"))
        self.new_btn.clicked.connect(self._new_recipe)
        self.dup_btn = QPushButton("Duplicar")
        self.dup_btn.clicked.connect(self._duplicate_recipe)
        self.del_btn = self.danger_button("Eliminar")
        self.del_btn.clicked.connect(self._delete_recipe)
        bar.addWidget(label)
        bar.addWidget(self.recipe_combo, 1)
        for b in (self.new_btn, self.dup_btn, self.del_btn):
            bar.addWidget(b)
        return bar

    def _build_editor(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("panel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        names = QHBoxLayout()
        names.setSpacing(8)
        n1 = QLabel("Nombre")
        n1.setObjectName("summary")
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(60)
        self.name_edit.editingFinished.connect(self._on_name_edited)
        n2 = QLabel("Sufijo del archivo final")
        n2.setObjectName("summary")
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setMaxLength(40)
        self.suffix_edit.setMaximumWidth(150)
        self.suffix_edit.setPlaceholderText("_receta")
        self.suffix_edit.editingFinished.connect(self._on_suffix_edited)
        names.addWidget(n1)
        names.addWidget(self.name_edit, 1)
        names.addWidget(n2)
        names.addWidget(self.suffix_edit)
        lay.addLayout(names)

        cols = QHBoxLayout()
        cols.setSpacing(14)

        # --- pasos
        left = QVBoxLayout()
        left.setSpacing(6)
        head = QLabel("Pasos (en orden)")
        head.setObjectName("panelTitle")
        left.addWidget(head)
        self.step_list = QListWidget()
        self.step_list.setObjectName("fileList")
        self.step_list.setMinimumHeight(96)
        self.step_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.step_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.step_list.currentRowChanged.connect(self._on_step_selected)
        self.step_list.model().rowsMoved.connect(self._on_steps_reordered)
        left.addWidget(self.step_list, 1)
        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.add_btn = QPushButton("Agregar paso ▾")
        self.add_btn.setObjectName("ghost")
        self.add_menu = QMenu(self)
        self.add_btn.setMenu(self.add_menu)
        self.add_menu.aboutToShow.connect(self._fill_add_menu)
        self.up_btn = QPushButton()
        self.up_btn.setIcon(icons.icon("chevron-up", "text"))
        self.up_btn.setToolTip("Subir paso")
        self.up_btn.setMinimumWidth(40)
        self.up_btn.clicked.connect(lambda: self._move_step(-1))
        self.down_btn = QPushButton()
        self.down_btn.setIcon(icons.icon("chevron-down", "text"))
        self.down_btn.setToolTip("Bajar paso")
        self.down_btn.setMinimumWidth(40)
        self.down_btn.clicked.connect(lambda: self._move_step(1))
        self.rm_btn = QPushButton("Quitar")
        self.rm_btn.clicked.connect(self._remove_step)
        for b in (self.add_btn, self.up_btn, self.down_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(self.rm_btn)
        left.addLayout(btns)
        cols.addLayout(left, 1)

        # --- parámetros del paso elegido
        right = QVBoxLayout()
        right.setSpacing(6)
        self.param_title = QLabel("Parámetros")
        self.param_title.setObjectName("panelTitle")
        right.addWidget(self.param_title)
        self.param_desc = QLabel("")
        self.param_desc.setObjectName("summary")
        self.param_desc.setWordWrap(True)
        right.addWidget(self.param_desc)
        self.param_holder = QWidget()
        self.param_holder.setObjectName("optionsHolder")
        self.param_grid = QGridLayout(self.param_holder)
        self.param_grid.setContentsMargins(0, 0, 14, 0)
        self.param_grid.setHorizontalSpacing(10)
        self.param_grid.setVerticalSpacing(8)
        self.param_grid.setColumnStretch(1, 1)
        scroll = QScrollArea()
        scroll.setObjectName("optionsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.param_holder)
        right.addWidget(scroll, 1)
        cols.addLayout(right, 1)
        lay.addLayout(cols, 1)

        self.problems = QLabel("")
        self.problems.setObjectName("warning")
        self.problems.setWordWrap(True)
        self.problems.setVisible(False)
        lay.addWidget(self.problems)
        return panel

    def _build_run_area(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        self.drop_zone = DropZone("Soltá tus archivos acá", "PDF (o .md/.txt si la receta empieza por Markdown)",
                                  multiple=True, extensions=ACCEPTED, filter_text=FILE_FILTER)
        self.drop_zone.setMinimumHeight(70)
        self.drop_zone.setMaximumHeight(84)
        self.drop_zone.files_dropped.connect(self.add_files)
        row.addWidget(self.drop_zone, 3)

        col = QVBoxLayout()
        col.setSpacing(4)
        self.inputs_list = QListWidget()
        self.inputs_list.setObjectName("fileList")
        self.inputs_list.setMaximumHeight(60)
        self.inputs_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.inputs_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.inputs_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.inputs_list.itemSelectionChanged.connect(self._refresh)
        self.inputs_list.model().rowsMoved.connect(self._refresh)
        col.addWidget(self.inputs_list, 1)
        small = QHBoxLayout()
        small.setSpacing(6)
        self.inputs_summary = QLabel("Sin archivos")
        self.inputs_summary.setObjectName("summary")
        self.remove_input_btn = QPushButton("Quitar")
        self.clear_inputs_btn = self.danger_button("Limpiar")
        self.remove_input_btn.clicked.connect(self._remove_inputs)
        self.clear_inputs_btn.clicked.connect(self._clear_inputs)
        for b in (self.remove_input_btn, self.clear_inputs_btn):
            b.setStyleSheet("padding: 3px 10px;")
        small.addWidget(self.inputs_summary, 1)
        small.addWidget(self.remove_input_btn)
        small.addWidget(self.clear_inputs_btn)
        col.addLayout(small)
        row.addLayout(col, 2)
        return row

    # ================================================================== recetas
    @property
    def recipe(self) -> Recipe | None:
        return self._recipes[self._cur] if 0 <= self._cur < len(self._recipes) else None

    def _fill_recipe_combo(self, select: int) -> None:
        self._building = True
        self.recipe_combo.clear()
        for r in self._recipes:
            self.recipe_combo.addItem(r.name)
        self._cur = min(select, len(self._recipes) - 1) if self._recipes else -1
        if self._cur >= 0:
            self.recipe_combo.setCurrentIndex(self._cur)
        self._building = False
        self._load_recipe()

    def _on_recipe_chosen(self, index: int) -> None:
        if self._worker is not None or index < 0:
            return
        self._cur = index
        self._load_recipe()
        self._clear_result()
        self._refresh()

    def _load_recipe(self) -> None:
        r = self.recipe
        self._building = True
        self.name_edit.setText(r.name if r else "")
        self.suffix_edit.setText(r.suffix if r else "")
        self.step_list.clear()
        if r:
            for s in r.steps:
                self.step_list.addItem(self._make_item(s))
        self._building = False
        self._renumber()
        if self.step_list.count():
            self.step_list.setCurrentRow(0)
        else:
            self._show_params(None)
        self._refresh()

    def _make_item(self, step: Step) -> QListWidgetItem:
        item = QListWidgetItem()
        item.setData(STEP_ROLE, step)
        return item

    def _renumber(self) -> None:
        for i in range(self.step_list.count()):
            item = self.step_list.item(i)
            step: Step = item.data(STEP_ROLE)
            item.setText(f"{i + 1}.  {pipelines.describe_step(step)}")
            item.setToolTip(STEP_DEFS[step.type].description)

    def _save(self) -> None:
        try:
            pipelines.save_recipes(self._recipes)
        except OSError as exc:
            self._set_status(f"No se pudo guardar las recetas: {exc}", "error")

    def _unique_name(self, base: str, ignore: int | None = None) -> str:
        taken = {r.name.casefold() for i, r in enumerate(self._recipes) if i != ignore}
        name, n = base, 2
        while name.casefold() in taken:
            name = f"{base} ({n})"
            n += 1
        return name

    def _new_recipe(self) -> None:
        if self._worker is not None:
            return
        self._recipes.append(Recipe(self._unique_name("Receta nueva"), "_receta", []))
        self._save()
        self._fill_recipe_combo(len(self._recipes) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _duplicate_recipe(self) -> None:
        r = self.recipe
        if r is None or self._worker is not None:
            return
        import copy

        clone = copy.deepcopy(r)
        clone.name = self._unique_name(f"{r.name} (copia)")
        self._recipes.append(clone)
        self._save()
        self._fill_recipe_combo(len(self._recipes) - 1)

    def _delete_recipe(self) -> None:
        r = self.recipe
        if r is None or self._worker is not None:
            return
        ans = QMessageBox.question(self, "Eliminar receta", f"¿Eliminar la receta «{r.name}»? No se puede deshacer.")
        if ans != QMessageBox.StandardButton.Yes:
            return
        del self._recipes[self._cur]
        self._save()
        self._fill_recipe_combo(max(0, self._cur - 1))
        self._clear_result()

    def _on_name_edited(self) -> None:
        r = self.recipe
        if r is None or self._building:
            return
        name = " ".join(self.name_edit.text().split())
        if not name:
            self.name_edit.setText(r.name)
            return
        if name.casefold() != r.name.casefold() and any(
                o.name.casefold() == name.casefold() for i, o in enumerate(self._recipes) if i != self._cur):
            self._set_status(f"Ya hay una receta llamada «{name}».", "error")
            self.name_edit.setText(r.name)
            return
        if name != r.name:
            r.name = name
            self.recipe_combo.setItemText(self._cur, name)
            self._save()

    def _on_suffix_edited(self) -> None:
        r = self.recipe
        if r is None or self._building:
            return
        suffix = pipelines.clean_suffix(self.suffix_edit.text())
        self.suffix_edit.setText(suffix)
        if suffix != r.suffix:
            r.suffix = suffix
            self._save()

    # ================================================================== pasos
    def _fill_add_menu(self) -> None:
        self.add_menu.clear()
        r = self.recipe
        present = {s.type for s in r.steps} if r else set()
        for key, d in STEP_DEFS.items():
            act = self.add_menu.addAction(icons.icon(d.icon, "#e2e8f0"), d.label)
            act.setToolTip(d.description)
            act.setEnabled(r is not None and not (key in ("md", "protect", "merge") and key in present))
            act.triggered.connect(lambda _=False, k=key: self._add_step(k))

    def _add_step(self, key: str) -> None:
        r = self.recipe
        if r is None or self._worker is not None:
            return
        step = pipelines.new_step(key)
        if key == "md":
            step.params["template"] = md_pdf.DEFAULT_PRESET
        pos = 0 if key == "md" else len(r.steps)
        if key != "protect" and r.steps and r.steps[-1].type == "protect":
            pos = len(r.steps) - 1  # nada va después de «Proteger»
        r.steps.insert(pos, step)
        self.step_list.insertItem(pos, self._make_item(step))
        self._renumber()
        self.step_list.setCurrentRow(pos)
        self._save()
        self._refresh()

    def _remove_step(self) -> None:
        r, row = self.recipe, self.step_list.currentRow()
        if r is None or row < 0 or self._worker is not None:
            return
        del r.steps[row]
        self.step_list.takeItem(row)
        self._renumber()
        if self.step_list.count():
            self.step_list.setCurrentRow(min(row, self.step_list.count() - 1))
        else:
            self._show_params(None)
        self._save()
        self._refresh()

    def _move_step(self, delta: int) -> None:
        r, row = self.recipe, self.step_list.currentRow()
        new = row + delta
        if r is None or row < 0 or not 0 <= new < len(r.steps) or self._worker is not None:
            return
        r.steps[row], r.steps[new] = r.steps[new], r.steps[row]
        item = self.step_list.takeItem(row)
        self.step_list.insertItem(new, item)
        self.step_list.setCurrentRow(new)
        self._renumber()
        self._save()
        self._refresh()

    def _on_steps_reordered(self, *_args) -> None:
        """Se arrastró un paso con el mouse: el orden de la receta pasa a ser el de la lista."""
        r = self.recipe
        if r is None or self._building:
            return
        r.steps = [self.step_list.item(i).data(STEP_ROLE) for i in range(self.step_list.count())]
        self._renumber()
        self._save()
        self._refresh()

    def _on_step_selected(self, row: int) -> None:
        r = self.recipe
        if self._building:
            return
        self._show_params(r.steps[row] if r and 0 <= row < len(r.steps) else None)
        self._refresh()

    # ---------------------------------------------------------------- parámetros dinámicos
    def _clear_params(self) -> None:
        while self.param_grid.count():
            w = self.param_grid.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _show_params(self, step: Step | None) -> None:
        self._clear_params()
        if step is None:
            self.param_title.setText("Parámetros")
            self.param_desc.setText("Elegí un paso de la lista para ajustarlo, o agregá uno con «Agregar paso».")
            return
        d = STEP_DEFS[step.type]
        self.param_title.setText(d.label)
        self.param_desc.setText(d.description)
        if not d.params:
            note = QLabel("Este paso no tiene parámetros." if step.type != "protect"
                          else "La contraseña se te pide al ejecutar la receta.")
            note.setObjectName("summary")
            self.param_grid.addWidget(note, 0, 0, 1, 2)
        for row, p in enumerate(d.params):
            w = self._make_editor(step, p)
            if p.kind == "bool":
                self.param_grid.addWidget(w, row, 0, 1, 2)
            else:
                lbl = QLabel(p.label)
                lbl.setObjectName("summary")
                lbl.setWordWrap(True)
                self.param_grid.addWidget(lbl, row, 0)
                self.param_grid.addWidget(w, row, 1)
        self.param_grid.setRowStretch(len(d.params) + 1, 1)

    def _make_editor(self, step: Step, p: Param) -> QWidget:
        value = step.params.get(p.key, p.default)

        def commit(v) -> None:
            step.params[p.key] = p.clean(v)
            self._renumber()
            self._save()
            self._refresh()

        if p.kind == "bool":
            w = QCheckBox(p.label)
            w.setChecked(bool(value))
            w.toggled.connect(commit)
            return w
        if p.kind in ("choice", "template"):
            w = NoWheelComboBox()
            if p.kind == "template":
                names = list(md_pdf.all_styles())
                if value not in names:
                    names.append(str(value))  # plantilla borrada: se muestra y el chequeo avisa
                for n in names:
                    w.addItem(n if n in md_pdf.all_styles() else f"{n} (no existe)", n)
            else:
                for v, text in p.options:
                    w.addItem(text, v)
            w.setCurrentIndex(max(0, w.findData(value)))
            w.activated.connect(lambda _i, c=w: commit(c.currentData()))
            return w
        if p.kind == "float":
            w = _NoWheelDouble()
            w.setDecimals(1 if p.step >= 0.1 else 2)
            w.setRange(p.lo, p.hi)
            w.setSingleStep(p.step)
            w.setSuffix(p.suffix)
            w.setValue(float(value))
            w.valueChanged.connect(commit)
            return w
        if p.kind == "int":
            w = _NoWheelInt()
            w.setRange(int(p.lo), int(p.hi))
            w.setSingleStep(int(p.step))
            w.setSuffix(p.suffix)
            w.setValue(int(value))
            w.valueChanged.connect(commit)
            return w
        w = QLineEdit(str(value))
        w.setPlaceholderText(p.placeholder)
        w.editingFinished.connect(lambda c=w: commit(c.text()))
        return w

    # ================================================================== archivos
    def add_files(self, paths: list[str]) -> None:
        if self._worker is not None:
            return
        have = {self.inputs_list.item(i).data(PATH_ROLE) for i in range(self.inputs_list.count())}
        rejected = []
        for path in paths:
            p = Path(path)
            if p.suffix.lower() not in ACCEPTED:
                rejected.append(p.name)
                continue
            if str(p) in have:
                continue
            item = QListWidgetItem(p.name)
            item.setData(PATH_ROLE, str(p))
            try:
                item.setToolTip(f"{p}\n{format_size(p.stat().st_size)}")
            except OSError:
                pass
            self.inputs_list.addItem(item)
            have.add(str(p))
        self._clear_result()
        self._set_status(("No se cargaron: " + ", ".join(rejected)) if rejected else "", "error" if rejected else "info")
        self._refresh()

    def _inputs(self) -> list[str]:
        return [self.inputs_list.item(i).data(PATH_ROLE) for i in range(self.inputs_list.count())]

    def _remove_inputs(self) -> None:
        if self._worker is not None:
            return
        for item in self.inputs_list.selectedItems():
            self.inputs_list.takeItem(self.inputs_list.row(item))
        self._refresh()

    def _clear_inputs(self) -> None:
        if self._worker is not None:
            return
        self.inputs_list.clear()
        self._clear_result()
        self._refresh()

    # ================================================================== ejecución
    def _problems(self) -> list[str]:
        r = self.recipe
        if r is None:
            return []
        return pipelines.check_recipe(r)

    def _start(self) -> None:
        r = self.recipe
        if r is None or self._worker is not None:
            return
        inputs = self._inputs()
        issues = pipelines.check_recipe(r) + pipelines.check_inputs(r, inputs)
        if issues:
            self._set_status(" ".join(issues), "error")
            return
        password = None
        if pipelines.needs_password(r):
            password = self._ask_password()
            if password is None:
                return
        self._clear_result()
        self._set_status(f"Ejecutando «{r.name}»…")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        worker = RecipeWorker(r, inputs, password, self)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_done)
        worker.failed.connect(lambda m: self._set_status(m if m.startswith("Receta") else f"No se pudo ejecutar: {m}",
                                                         "info" if m.startswith("Receta") else "error"))
        worker.finished.connect(self._worker_finished)
        self._worker = worker
        self._refresh()
        worker.start()

    def _ask_password(self) -> str | None:
        pw, ok = QInputDialog.getText(self, "Proteger con contraseña", "Contraseña para el PDF final:",
                                      QLineEdit.EchoMode.Password)
        if not ok:
            return None
        if not pw:
            self._set_status("La contraseña no puede estar vacía.", "error")
            return None
        again, ok = QInputDialog.getText(self, "Proteger con contraseña", "Repetí la contraseña:",
                                         QLineEdit.EchoMode.Password)
        if not ok:
            return None
        if again != pw:
            self._set_status("Las contraseñas no coinciden.", "error")
            return None
        return pw

    def _cancel(self) -> None:
        if self._worker is not None:
            self._worker.requestInterruption()
            self.cancel_btn.setEnabled(False)
            self._set_status("Cancelando…")

    def _on_progress(self, done: int, total: int, message: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self._set_status(message)

    def _on_done(self, results: list, errors: list) -> None:
        if not results:
            self._set_status("No se pudo procesar ningún archivo: " + "; ".join(errors), "error")
            return
        pages = sum(x.pages for x in results)
        head = (f"✔ «{Path(results[0].path).name}»" if len(results) == 1
                else f"✔ {plural(len(results), 'archivo', 'archivos')} listos")
        msg = f"{head} · {plural(pages, 'página', 'páginas') + ' · ' if pages else ''}{pipelines.summarize(results)}"
        if errors:
            msg += f"\n{plural(len(errors), 'archivo con error', 'archivos con error')}: " + "; ".join(errors)
        self._set_status(msg, "success" if not errors else "info")
        self._open_dir = str(Path(results[0].path).parent)
        self.open_btn.setVisible(True)
        if len(results) == 1 and not pipelines.needs_password(self.recipe) and results[0].pages:
            self.set_chain_path(results[0].path)

    def _worker_finished(self) -> None:
        w, self._worker = self._worker, None
        if w is not None:
            w.deleteLater()
        self.progress.setVisible(False)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(True)
        self._refresh()

    def _open_folder(self) -> None:
        if self._open_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._open_dir))

    # ================================================================== estado
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status.setText(text)
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _clear_result(self) -> None:
        self.open_btn.setVisible(False)
        self.set_chain_path(None)

    def _refresh(self, *_args) -> None:
        if self._building:
            return
        idle = self._worker is None
        r = self.recipe
        has_recipe = r is not None
        problems = self._problems()
        self.problems.setText("⚠ " + " ".join(problems) if problems else "")
        self.problems.setVisible(bool(problems))
        inputs = self._inputs()
        input_issue = pipelines.check_inputs(r, inputs) if r and inputs else []
        total = 0
        for p in inputs:
            try:
                total += Path(p).stat().st_size
            except OSError:
                pass
        self.inputs_summary.setText(
            "Sin archivos" if not inputs else f"{plural(len(inputs), 'archivo', 'archivos')} · {format_size(total)}")
        if input_issue and idle:
            self._set_status(" ".join(input_issue), "error")
        self.run_btn.setEnabled(idle and has_recipe and not problems and bool(inputs) and not input_issue)
        self.run_btn.setText(f"Ejecutar receta" if not r else f"Ejecutar «{r.name[:22]}{'…' if len(r.name) > 22 else ''}»")
        self.cancel_btn.setVisible(not idle)
        row = self.step_list.currentRow()
        self.up_btn.setEnabled(idle and row > 0)
        self.down_btn.setEnabled(idle and 0 <= row < self.step_list.count() - 1)
        self.rm_btn.setEnabled(idle and row >= 0)
        self.add_btn.setEnabled(idle and has_recipe)
        for w in (self.name_edit, self.suffix_edit, self.step_list, self.new_btn, self.recipe_combo, self.drop_zone,
                  self.inputs_list):
            w.setEnabled(idle and (has_recipe or w in (self.new_btn, self.recipe_combo, self.drop_zone, self.inputs_list)))
        self.dup_btn.setEnabled(idle and has_recipe)
        self.del_btn.setEnabled(idle and has_recipe)
        self.remove_input_btn.setEnabled(idle and bool(self.inputs_list.selectedItems()))
        self.clear_inputs_btn.setEnabled(idle and bool(inputs))
        self.param_holder.setEnabled(idle)

    # ================================================================== BaseView
    def load_path(self, path: str) -> None:
        self.add_files([path])

    def reset(self) -> None:
        if self._worker is not None:
            return
        self.inputs_list.clear()
        self._set_status("")
        self._clear_result()
        self.progress.setVisible(False)
        self._refresh()

    def shutdown(self) -> None:
        if self._worker is not None:
            self._worker.requestInterruption()
            self._worker.wait(60000)
