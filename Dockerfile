FROM python:3.11.16-slim

# Word / Excel / PowerPoint を PDF に変換するために LibreOffice を入れる。
# フルの libreoffice パッケージは Base や Draw まで付いてきて重いので、
# 実際に使う3つに絞る。日本語の文書が字化けしないよう Noto CJK も入れる。
# IPAex ゴシックは透かしの文字用（reportlab が埋め込めるのは TrueType だけ）。
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        fonts-noto-cjk \
        fonts-ipaexfont-gothic \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# LibreOffice を root で動かさない。訪問者がアップロードしたファイルを
# そのまま外部プロセスに渡すので、権限は絞っておく。
#
# useradd に -m を付けてホームを作るのは、LibreOffice が書き込み可能な
# プロファイル置き場を要求するため。ヘッドレスでも、置き場が無いか
# 書き込めないと起動に失敗する。
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser
ENV HOME=/home/appuser

# Cloud Run は PORT 環境変数でポートを渡す（既定 8080）。
# $PORT を展開させるためシェル形式で書く（JSON 配列で書くと文字列 "$PORT" のまま渡る）。
ENV PORT=8080
CMD streamlit run main.py --server.port=$PORT --server.address=0.0.0.0
