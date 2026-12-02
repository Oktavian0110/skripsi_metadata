import logging
# pdf_extractor.py

import os
import gdown
import shutil # <--- Pindahkan ke atas
import glob   # <--- Pindahkan ke atas
from PyPDF2 import PdfReader
import pandas as pd
import re
import requests

class PdfExtractor:
    """
    Mengekstrak metadata dan teks lengkap dari dokumen PDF.
    Menggunakan gdown untuk menangani link Google Drive dan mendeteksi nama file asli.
    """

    @staticmethod
    def _safe_pdf_date(meta, attr):
        """Membaca tanggal PDF tanpa menggagalkan seluruh dokumen bila formatnya tidak standar."""
        if not meta:
            return None
        try:
            return getattr(meta, attr)
        except Exception as e:
            logging.warning(f"Tanggal '{attr}' pada PDF tidak valid, dikosongkan: {e}")
            return None

    def _extract_single_pdf_metadata(self, file_path):
        """Mengekstrak metadata dari satu file PDF lokal."""
        try:
            reader = PdfReader(file_path)
            meta = reader.metadata
            
            full_text = ""
            for page in reader.pages:
                try:
                    page_text = page.extract_text()
                    if page_text:
                        full_text += page_text + "\n"
                except Exception:
                    continue

            # Ambil nama file asli dari path
            filename = os.path.basename(file_path)

            metadata = {
                'file_name': filename,  # <--- Ini sekarang akan mengambil nama asli
                'title': meta.title if meta and meta.title else "Unknown",
                'author': meta.author if meta and meta.author else "Unknown",
                'num_pages': len(reader.pages),
                'creation_date': self._safe_pdf_date(meta, 'creation_date'),
                'modification_date': self._safe_pdf_date(meta, 'modification_date'),
                'full_text': full_text,
                'word_count': len(full_text.split())
            }
            return metadata
        except Exception as e:
            logging.error(f"Error membaca file PDF {os.path.basename(file_path)}: {e}")
            return None

    def extract_metadata_from_gdrive_links(self, links):
        """Menerima list link, mengunduh via gdown dengan nama asli, dan mengekstrak metadata."""
        if not links:
            return ('invalid_link', [])
        
        link = links[0] 
        downloaded_file = None
        
        try:
            downloaded_file = gdown.download(link, quiet=True, fuzzy=True)
            
            # Cek apakah download berhasil
            if not downloaded_file or not os.path.exists(downloaded_file):
                 return ('download_error', [])

            # Cek apakah file kosong
            if os.path.getsize(downloaded_file) == 0:
                return ('download_error', [])

            # Cek Header PDF (Untuk memastikan bukan file HTML/Login page)
            with open(downloaded_file, 'rb') as f:
                header = f.read(4)
                if header != b'%PDF':
                    # Jika bukan PDF, hapus dan return private
                    return ('private', [])

            # Ekstrak metadata (sekarang downloaded_file memiliki nama asli)
            metadata = self._extract_single_pdf_metadata(downloaded_file)
            
            if metadata:
                return ('success', [metadata])
            else:
                return ('processing_error', [])

        except Exception as e:
            logging.error(f"Gagal memproses link {link}: {e}")
            return ('download_error', [])
            
        finally:
            if downloaded_file and os.path.exists(downloaded_file):
                try:
                    os.remove(downloaded_file)
                except PermissionError:
                    pass 
                    
        return ('unknown_error', [])

    def extract_metadata_from_local_file(self, file_path):
        """Wrapper untuk file lokal."""
        try:
            metadata = self._extract_single_pdf_metadata(file_path)
            if metadata:
                return ('success', [metadata])
            else:
                return ('processing_error', [])
        except Exception as e:
            logging.error(f"Error mengekstrak file lokal {os.path.basename(file_path)}: {e}")
            return ('unknown_error', [])    
        
    # ------------------------------------------------------------------
    # Batch folder Google Drive
    # ------------------------------------------------------------------
    DRIVE_API_URL = "https://www.googleapis.com/drive/v3/files"
    FOLDER_MIME = "application/vnd.google-apps.folder"

    @staticmethod
    def _parse_folder_id(folder_url):
        """Mengambil ID folder dari berbagai format URL Google Drive."""
        m = re.search(r"/folders/([A-Za-z0-9_-]+)", folder_url) or re.search(r"[?&]id=([A-Za-z0-9_-]+)", folder_url)
        return m.group(1) if m else None

    def _list_pdf_files(self, folder_id, api_key):
        """
        Mendaftar seluruh PDF dalam folder (termasuk subfolder) melalui Google Drive API v3.
        Tidak dibatasi 50 file seperti gdown.download_folder, karena memakai paginasi API.
        """
        files, queue = [], [folder_id]
        while queue:
            current = queue.pop()
            page_token = None
            while True:
                params = {
                    "q": f"'{current}' in parents and trashed = false",
                    "fields": "nextPageToken, files(id, name, mimeType)",
                    "pageSize": 1000,
                    "key": api_key,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                }
                if page_token:
                    params["pageToken"] = page_token
                resp = requests.get(self.DRIVE_API_URL, params=params, timeout=30)
                resp.raise_for_status()
                data = resp.json()
                for f in data.get("files", []):
                    if f["mimeType"] == self.FOLDER_MIME:
                        queue.append(f["id"])
                    elif f["mimeType"] == "application/pdf" or f["name"].lower().endswith(".pdf"):
                        files.append(f)
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        return files

    @staticmethod
    def _unique_name(name, used):
        """Mencegah file bernama sama saling menimpa (misal mahasiswa mengunggah 2x)."""
        base, ext = os.path.splitext(name)
        candidate, i = name, 2
        while candidate in used:
            candidate = f"{base} ({i}){ext}"
            i += 1
        used.add(candidate)
        return candidate

    def extract_metadata_from_gdrive_folder(self, folder_url):
        """Mendownload seluruh PDF dalam folder GDrive (tanpa batas 50 file) lalu mengekstrak metadatanya."""
        output_folder = 'temp_gdrive_folder'
        if os.path.exists(output_folder):
            shutil.rmtree(output_folder)
        os.makedirs(output_folder)

        try:
            folder_id = self._parse_folder_id(folder_url)
            if not folder_id:
                return ('invalid_link', [])

            api_key = os.getenv('GOOGLE_DRIVE_API_KEY')
            metadata_list = []

            if api_key:
                pdf_files = self._list_pdf_files(folder_id, api_key)
                logging.info(f"Folder {folder_id}: {len(pdf_files)} PDF ditemukan via Drive API")
                used = set()
                for f in pdf_files:
                    target = os.path.join(output_folder, self._unique_name(f["name"], used))
                    try:
                        path = gdown.download(id=f["id"], output=target, quiet=True)
                        if not path or not os.path.exists(path):
                            logging.warning(f"Gagal mengunduh {f['name']} ({f['id']})")
                            continue
                        meta = self._extract_single_pdf_metadata(path)
                        if meta:
                            metadata_list.append(meta)
                    except Exception as e:
                        logging.warning(f"Lewati {f['name']}: {e}")
            else:
                # Fallback tanpa API key: gdown hanya mampu membaca 50 item pertama
                logging.warning("GOOGLE_DRIVE_API_KEY tidak diset; memakai gdown (maksimal 50 file per folder).")
                gdown.download_folder(url=folder_url, output=output_folder, quiet=False,
                                      use_cookies=False, remaining_ok=True)
                for file_path in glob.glob(f"{output_folder}/**/*.pdf", recursive=True):
                    meta = self._extract_single_pdf_metadata(file_path)
                    if meta:
                        metadata_list.append(meta)

            return ('success', metadata_list)
        except requests.HTTPError as e:
            logging.error(f"Drive API menolak permintaan folder {folder_url}: {e}")
            return ('private', [])
        except Exception as e:
            logging.error(f"Gagal memproses folder {folder_url}: {e}")
            return ('download_error', [])
        finally:
            if os.path.exists(output_folder):
                shutil.rmtree(output_folder)
