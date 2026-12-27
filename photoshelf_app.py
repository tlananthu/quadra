import os
import sys
import shutil
import subprocess
import webview

def get_base_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

def get_app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

class PhotoShelfAPI:
    """Native Windows helpers you can call from JS via window.pywebview.api.*"""

    def open_in_explorer(self, full_path):
        """Selects a photo or opens a folder in Windows File Explorer."""
        if os.path.isfile(full_path):
            subprocess.Popen(['explorer', '/select,', os.path.normpath(full_path)])
        elif os.path.isdir(full_path):
            os.startfile(os.path.normpath(full_path))
        return True

    def move_to_local_trash(self, root_path, rel_path):
        """Moves a file into <root>/_Trash/ preserving its relative path."""
        src = os.path.normpath(os.path.join(root_path, rel_path))
        dst = os.path.normpath(os.path.join(root_path, '_Trash', rel_path))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        return dst

if __name__ == '__main__':
    html_file = os.path.join(get_base_dir(), 'photoshelf.html')
    profile_dir = os.path.join(get_app_dir(), 'photoshelf_data')
    os.makedirs(profile_dir, exist_ok=True)

    api = PhotoShelfAPI()
    webview.create_window(
        title='PhotoShelf',
        url=html_file,
        js_api=api,
        width=1280,
        height=820,
        min_size=(900, 600),
    )

    # http_server=True enables File System Access API; private_mode=False keeps IndexedDB
    webview.start(
        http_server=True,
        http_port=8765,
        private_mode=False,
        storage_path=profile_dir,
        gui='edgechromium',
    )