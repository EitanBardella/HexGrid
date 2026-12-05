# -*- mode: python ; coding: utf-8 -*-
"""Build de HexGrid v1.2.0:  pyinstaller HexGrid.spec --noconfirm   →   dist\\HexGrid\\HexGrid.exe

Modo --onedir y --windowed (sin consola). Sólo se empaquetan los recursos que la app usa
(assets/icons, assets/styles y el ícono): nada de archivos sueltos de la carpeta de trabajo.
"""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None

hidden = (
    ["win32com", "win32com.client", "win32api", "win32con", "pythoncom", "pywintypes",
     "pymupdf", "fitz", "cv2", "numpy", "onnxruntime", "rapidocr_onnxruntime", "pyclipper", "shapely", "yaml", "six", "openpyxl", "pdf2docx", "PIL._imaging", "PySide6.QtSvg",
     "ziamath", "ziafont", "latex2mathml"]  # fórmulas LaTeX (md_math las importa recién al componer: PyInstaller no las ve)
    + collect_submodules("markdown")  # las extensiones (tables, fenced_code…) se importan por nombre
    + collect_submodules("pdf2docx")
    + collect_submodules("openpyxl")
    + collect_submodules("rapidocr_onnxruntime")  # OCR: detección, clasificación y reconocimiento
)

# OCR: modelos .onnx, config.yaml y demás datos internos de rapidocr_onnxruntime (+ las DLL de onnxruntime)
ocr_datas = collect_data_files("rapidocr_onnxruntime", includes=["**/*.yaml", "**/*.onnx", "**/*.txt"])
ocr_binaries = collect_dynamic_libs("onnxruntime")

# Fórmulas LaTeX del Markdown → PDF: la fuente matemática (STIX Two Math) de ziamath/ziafont y los símbolos de latex2mathml
math_datas = collect_data_files("ziamath") + collect_data_files("ziafont") + collect_data_files("latex2mathml")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=ocr_binaries,
    datas=[
        ("assets/icons", "assets/icons"),
        ("assets/styles", "assets/styles"),
        ("assets/app_icon.ico", "assets"),
        ("assets/ocr", "assets/ocr"),  # reconocedor latino (PP-OCRv5): tildes, ñ, ¿ ¡
    ] + ocr_datas + math_datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
        "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
        "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "tkinter", "matplotlib", "pymupdf4llm", "pymupdf_layout",
    ],
    noarchive=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # --onedir
    name="HexGrid",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # --windowed
    icon="assets/app_icon.ico",
    version="version_info.txt",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="HexGrid",
)

# Guía para usuarios finales: junto a HexGrid.exe (en la raíz del paquete, no dentro de _internal)
import os
import shutil

shutil.copy2("INSTALACION.txt", os.path.join(DISTPATH, "HexGrid", "INSTALACION.txt"))
