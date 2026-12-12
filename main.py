"""Консольная точка входа для обоих вариантов задания."""

import argparse
import sys
from contextlib import closing

from synchronizer.config import load_settings
from synchronizer.errors import ConfigError
from synchronizer.logging_setup import open_log
from synchronizer.sync import Synchronizer
from synchronizer.yandex_disk import YandexDisk


def arguments(argv):
    parser = argparse.ArgumentParser(
        description="Зеркало локальной папки на Яндекс Диске. "
        "Лишние облачные файлы попадут в корзину."
    )
    parser.add_argument(
        "--config", default=".env", help="файл .env или config.ini"
    )
    parser.add_argument(
        "--once", action="store_true", help="выполнить один цикл"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="один раз показать план без записи на Диск",
    )
    return parser.parse_args(argv)


def execute(settings, args, logger):
    logger.info(f"Начало синхронизации папки {settings.local_dir}.")
    disk = YandexDisk(settings.token, settings.remote_dir)
    with closing(disk):
        service = Synchronizer(settings.local_dir, disk, logger, args.dry_run)
        try:
            if args.once or args.dry_run:
                return 0 if service.sync_once() else 1
            service.run(settings.interval)
        except ConfigError as error:
            logger.error(f"Ошибка настроек — {error}")
            return 2
        except KeyboardInterrupt:
            logger.info("Синхронизация остановлена.")
            return 0


def main(argv=None):
    args = arguments(argv)
    try:
        settings = load_settings(args.config)
        with open_log(settings) as logger:
            return execute(settings, args, logger)
    except ConfigError as error:
        print(f"Ошибка настроек — {error}", file=sys.stderr)
        return 2
    except ImportError:
        print("Установите пакеты из requirements.txt.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Синхронизация остановлена.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
