FROM python:3.12-slim

# ============================================================
# GDPval 评估沙箱环境
# 预装文档处理、OCR、音视频、数据分析等工具
# ============================================================

# 系统工具
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    # LibreOffice: 文档转换 (docx/xlsx/pptx → pdf/text)
    libreoffice \
    # Tesseract OCR: 图像文字识别
    tesseract-ocr \
    tesseract-ocr-eng \
    # FFmpeg: 音视频处理
    ffmpeg \
    # PDF 处理
    poppler-utils \
    ghostscript \
    # 图像处理依赖
    libgl1 \
    libglib2.0-0 \
    # 通用工具
    wget \
    curl \
    unzip \
    git \
    jq \
    && rm -rf /var/lib/apt/lists/*

# Python 数据分析 & 文档处理库
RUN pip install --no-cache-dir \
    # 数据分析
    pandas \
    numpy \
    scipy \
    scikit-learn \
    sympy \
    polars \
    # 可视化
    matplotlib \
    seaborn \
    plotly \
    # Excel 处理
    openpyxl \
    xlrd \
    xlsxwriter \
    # Word 处理
    python-docx \
    # PowerPoint 处理
    python-pptx \
    # PDF 处理
    PyPDF2 \
    pymupdf \
    pdf2image \
    reportlab \
    fpdf2 \
    # OCR
    pytesseract \
    # 图像处理
    pillow \
    opencv-python-headless \
    # 音视频处理
    pydub \
    moviepy \
    # Web / 文本处理
    beautifulsoup4 \
    lxml \
    requests \
    httpx \
    markdown \
    # 数据格式
    jsonschema \
    pyyaml \
    tabulate \
    csv23 \
    # 其他常用
    chardet \
    python-dateutil \
    tqdm \
    rich

WORKDIR /workspace
