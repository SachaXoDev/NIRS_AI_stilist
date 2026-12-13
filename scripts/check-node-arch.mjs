// `npm run dev` падает с «Cannot find native binding», когда на Apple Silicon запущен x64 Node:
// rolldown ищет darwin-x64 binding, которого в node_modules нет. Сборка (`npm run build`) работает
// и на x64, поэтому проверка стоит только перед dev-сервером.
import { cpus } from 'node:os';

const appleSilicon = process.platform === 'darwin' && /Apple/i.test(cpus()[0]?.model ?? '');

if (appleSilicon && process.arch === 'x64') {
  console.error(
    `Запущен x64 Node ${process.version} (${process.execPath}) на Apple Silicon — dev-сервер Vite не стартует.\n` +
    'Нужен arm64 Node: выполните `nvm use` (версия в .nvmrc) или поставьте arm64 Node и повторите.',
  );
  process.exit(1);
}
