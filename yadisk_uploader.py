import zipfile
from pathlib import Path
import yadisk


def zip_and_upload_to_yadisk(archive_dir: Path, yd_token: str | None, remote_folder: str = "/Search_Quality_Archive") -> str:
    """Упаковывает папку с артефактами в ZIP, загружает на Яндекс Диск и возвращает публичную ссылку."""
    zip_path = Path(f"{archive_dir.name}.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in archive_dir.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(archive_dir))
                
    # return str(zip_path)
    

    if not yd_token:
        print("YANDEX_DISK_TOKEN не задан в .env. Локальный архив сохранён:", zip_path)
        return str(zip_path)

    y = yadisk.YaDisk(token=yd_token)
    if not y.check_token():
        raise RuntimeError("Неверный YANDEX_DISK_TOKEN! Проверьте токен в файле .env")

    if not y.exists(remote_folder):
        y.mkdir(remote_folder)

    remote_file = f"{remote_folder}/{zip_path.name}"
    y.upload(str(zip_path), remote_file, overwrite=True)
    y.publish(remote_file)
    meta = y.get_meta(remote_file)
    public_url = meta.public_url

    print(f"Архив загружен на Яндекс Диск: {remote_file}")
    print(f"Публичная ссылка на архив: {public_url}")
    return public_url