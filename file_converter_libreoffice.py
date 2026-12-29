import logging
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time

from PIL import Image

from app_utils import ConversionBusy

# 変換の経過は標準出力ではなくログに出す（公開環境で画面やログを汚さないため）
logger = logging.getLogger(__name__)

# 変換は重いので、サーバー全体で同時に1件だけ動かす
_conversion_slot = threading.Semaphore(1)
WAIT_SECONDS = 60
CONVERT_SECONDS = 60


def run_conversion(cmd):
    """変換コマンドを1件ずつ実行する。時間切れなら子プロセスごと止める。

    soffice は本体（soffice.bin）を別プロセスで起動するので、
    subprocess.run の timeout では本体が残る。
    """
    if not _conversion_slot.acquire(timeout=WAIT_SECONDS):
        raise ConversionBusy()
    try:
        options = {}
        if sys.platform == 'win32':
            options['creationflags'] = subprocess.CREATE_NO_WINDOW
        else:
            options['start_new_session'] = True

        process = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **options)
        try:
            stdout, stderr = process.communicate(timeout=CONVERT_SECONDS)
        except subprocess.TimeoutExpired:
            if sys.platform == 'win32':
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        return process.returncode, stdout, stderr
    finally:
        _conversion_slot.release()


def check_libreoffice_installation():
    """
    LibreOfficeがインストールされているかチェック
    """
    try:
        get_libreoffice_command()
        return True
    except Exception:
        return False


def get_libreoffice_command():
    """
    環境に応じたLibreOfficeコマンドを取得
    """
    logger.debug("=== LibreOffice検索開始 ===")

    # Windows用の標準インストールパスを優先（初回起動を考慮してタイムアウトを延長）
    windows_paths = [
        r'C:\Program Files\LibreOffice\program\soffice.exe',
        r'C:\Program Files (x86)\LibreOffice\program\soffice.exe'
    ]

    for path in windows_paths:
        if os.path.exists(path):
            try:
                logger.debug(f"テスト中（Windows標準パス）: {path}")

                # Windowsでコンソールウィンドウを非表示にする
                startupinfo = None
                if sys.platform == 'win32':
                    startupinfo = subprocess.STARTUPINFO()
                    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                    startupinfo.wShowWindow = subprocess.SW_HIDE

                result = subprocess.run(
                    [path, '--version'],
                    capture_output=True,
                    text=True,
                    timeout=15,  # 15秒に延長
                    startupinfo=startupinfo,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
                )
                if result.returncode == 0:
                    logger.debug(f"LibreOfficeが見つかりました: {path}")
                    return path
            except subprocess.TimeoutExpired:
                logger.debug(f"{path} タイムアウト（LibreOfficeの初回起動が遅い可能性）")
                # タイムアウトしても、実際の変換では動作する可能性があるので、このパスを返す
                logger.debug(f"タイムアウトしましたが、このパスを使用します: {path}")
                return path
            except FileNotFoundError:
                logger.debug(f"ファイルが見つかりません: {path}")
                continue

    # PATHからコマンドを試す
    path_commands = ['soffice', 'libreoffice', 'libreoffice7.0']

    for cmd in path_commands:
        try:
            logger.debug(f"テスト中（PATH）: {cmd}")

            # Windowsでコンソールウィンドウを非表示にする
            startupinfo = None
            if sys.platform == 'win32':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE

            result = subprocess.run(
                [cmd, '--version'],
                capture_output=True,
                text=True,
                timeout=10,
                startupinfo=startupinfo,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
            )
            if result.returncode == 0:
                logger.debug(f"LibreOfficeが見つかりました: {cmd}")
                return cmd
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            logger.debug(f"{cmd} で失敗: {type(e).__name__}")
            continue

    logger.debug("=== LibreOffice検索終了（見つからず） ===")
    raise Exception("LibreOfficeが見つかりません。LibreOfficeをインストールしてください。")




def convert_to_pdf(input_path, output_dir):
    """
    Convert supported files to PDF using LibreOffice
    Supports: Images (jpg, jpeg, png), Word (docx, doc), Excel (xlsx, xls), PowerPoint (pptx, ppt), OpenDocument (odt, ods, odp)
    """
    file_ext = os.path.splitext(input_path)[1].lower()
    file_name = os.path.splitext(os.path.basename(input_path))[0]
    output_path = os.path.join(output_dir, f"{file_name}.pdf")

    try:
        if file_ext in ['.jpg', '.jpeg', '.png']:
            # 画像ファイルの場合はPillowを使用
            image = Image.open(input_path)
            if image.mode != 'RGB':
                image = image.convert('RGB')
            image.save(output_path, "PDF", resolution=100.0)
            image.close()

        elif file_ext in ['.xlsx', '.xls', '.docx', '.doc', '.pptx', '.ppt', '.odt', '.ods', '.odp']:
            # Office文書の場合はLibreOfficeを使用
            libreoffice_cmd = get_libreoffice_command()

            # LibreOffice はユーザープロファイルを1つしか同時に開けない。
            # 共有サーバー上で複数の変換が重なるとプロファイルのロックで失敗するため、
            # 変換ごとに専用のプロファイルディレクトリを割り当てる。
            profile_dir = os.path.join(output_dir, "_lo_profile")
            profile_url = pathlib.Path(profile_dir).as_uri()

            cmd = [
                libreoffice_cmd,
                '--headless',
                '--norestore',
                '-env:UserInstallation=%s' % profile_url,
                '--convert-to', 'pdf',
                '--outdir', output_dir,
                input_path
            ]

            returncode, stdout, stderr = run_conversion(cmd)
            if returncode != 0:
                raise Exception(f"LibreOffice変換エラー (終了コード: {returncode}): {stderr or stdout}")

        else:
            raise Exception(f"サポートされていないファイル形式: {file_ext}")

        # 変換後のファイルが存在するか確認
        max_wait_time = 10  # 最大10秒待機
        wait_time = 0
        while not os.path.exists(output_path) and wait_time < max_wait_time:
            time.sleep(1)
            wait_time += 1

        if not os.path.exists(output_path):
            raise Exception(f"変換後のPDFファイルが見つかりません: {output_path}")

        return output_path

    except (subprocess.TimeoutExpired, ConversionBusy):
        raise
    except Exception as e:
        raise Exception(f"ファイル {input_path} のPDF変換エラー: {e}")


def get_supported_extensions():
    """対応しているファイル拡張子のリストを返す"""
    return ['jpg', 'jpeg', 'png', 'pdf', 'xlsx', 'xls', 'docx', 'doc', 'pptx', 'ppt', 'odt', 'ods', 'odp']
