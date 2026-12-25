
export const langSubset = [
  'python',
  'javascript',
  'java',
  'go',
  'bash',
  'c',
  'cpp',
  'csharp',
  'css',
  'diff',
  'graphql',
  'json',
  'kotlin',
  'less',
  'lua',
  'makefile',
  'markdown',
  'objectivec',
  'perl',
  'php',
  'php-template',
  'plaintext',
  'python-repl',
  'r',
  'ruby',
  'rust',
  'scss',
  'shell',
  'sql',
  'swift',
  'typescript',
  'vbnet',
  'wasm',
  'xml',
  'yaml',
];

enum Languages {
  c = 'c',
  cpp = 'cpp',
  d = 'd',
  f90 = 'f90',
  go = 'go',
  java = 'java',
  js = 'js',
  php = 'php',
  py = 'py',
  rs = 'rs',
  ts = 'ts',
}

// Create a mapping of common variations to the enum values
const languageAliases: Record<string, Languages | undefined> = {
  // C
  c: Languages.c,

  // C++
  cpp: Languages.cpp,
  'c++': Languages.cpp,
  cplusplus: Languages.cpp,

  // D
  d: Languages.d,

  // Fortran
  f90: Languages.f90,
  fortran: Languages.f90,
  fortran90: Languages.f90,

  // Go
  go: Languages.go,
  golang: Languages.go,

  // Java
  java: Languages.java,

  // JavaScript
  js: Languages.js,
  javascript: Languages.js,
  node: Languages.js,
  nodejs: Languages.js,

  // PHP
  php: Languages.php,

  // Python
  py: Languages.py,
  python: Languages.py,
  python3: Languages.py,

  // Rust
  rs: Languages.rs,
  rust: Languages.rs,

  // TypeScript
  ts: Languages.ts,
  typescript: Languages.ts,
};

export function normalizeLanguage(lang: string): Languages | string {
  const normalizedLang = lang.toLowerCase().trim();
  const validLang = languageAliases[normalizedLang];

  if (!validLang) {
    return '';
  }

  return validLang;
}
