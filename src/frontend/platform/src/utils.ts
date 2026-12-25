// @ts-strict-ignore
import clsx, { ClassValue } from "clsx";
import cloneDeep from "lodash-es/cloneDeep";
import { twMerge } from "tailwind-merge";
import {
  APITemplateType,
} from "./types/api";
import {
  IVarHighlightType,
} from "./types/components";

export function classNames(...classes: Array<string>) {
  return classes.filter(Boolean).join(" ");
}

export enum TypeModal {
  TEXT = 1,
  PROMPT = 2,
}

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

// 从模板中复制template
export function updateTemplate(
  reference: APITemplateType,
  objectToUpdate: APITemplateType
): APITemplateType {
  const clonedObject: APITemplateType = cloneDeep(reference); // temp clone

  // Loop through each key in the reference object
  for (const tmpkey in clonedObject) {
    if (!objectToUpdate[tmpkey]) continue // 没有的 key直接使用template对象
    // If the tmpkey is not in the object to update, add it
    if (objectToUpdate[tmpkey] && (objectToUpdate[tmpkey].value || objectToUpdate[tmpkey].type === 'bool')) {
      clonedObject[tmpkey].value = objectToUpdate[tmpkey].value;
    }
    if (
      objectToUpdate[tmpkey] &&
      objectToUpdate[tmpkey].advanced !== null &&
      objectToUpdate[tmpkey].advanced !== undefined
    ) {
      clonedObject[tmpkey].advanced = objectToUpdate[tmpkey].advanced;
    }

    // file_path的文件类型不覆盖
    if (tmpkey === 'file_path') {
      clonedObject[tmpkey].fileTypes = objectToUpdate[tmpkey].fileTypes
      clonedObject[tmpkey].suffixes = objectToUpdate[tmpkey].suffixes
    }
    if (objectToUpdate[tmpkey].hasOwnProperty('required')) {
      clonedObject[tmpkey].required = objectToUpdate[tmpkey].required
    }
    if (objectToUpdate[tmpkey].hasOwnProperty('show')) {
      clonedObject[tmpkey].show = objectToUpdate[tmpkey].show
    }
    if (objectToUpdate[tmpkey].hasOwnProperty('l2')) {
      clonedObject[tmpkey].l2 = objectToUpdate[tmpkey].l2
      clonedObject[tmpkey].l2_name = objectToUpdate[tmpkey].l2_name
    }
    if (objectToUpdate[tmpkey].hasOwnProperty('collection_id')) {
      clonedObject[tmpkey].collection_id = objectToUpdate[tmpkey].collection_id
    }
  }
  return clonedObject;
}

interface languageMap {
  [key: string]: string | undefined;
}

export const programmingLanguages: languageMap = {
  javascript: ".js",
  python: ".py",
  java: ".java",
  c: ".c",
  cpp: ".cpp",
  "c++": ".cpp",
  "c#": ".cs",
  ruby: ".rb",
  php: ".php",
  swift: ".swift",
  "objective-c": ".m",
  kotlin: ".kt",
  typescript: ".ts",
  go: ".go",
  perl: ".pl",
  rust: ".rs",
  scala: ".scala",
  haskell: ".hs",
  lua: ".lua",
  shell: ".sh",
  sql: ".sql",
  html: ".html",
  css: ".css",
  // add more file extensions here, make sure the key is same as language prop in CodeBlock.tsx component
};

export function buildInputs(tabsState, id) {
  if (tabsState &&
    tabsState[id] &&
    tabsState[id].formKeysData &&
    tabsState[id].formKeysData.input_keys && tabsState[id].formKeysData.input_keys.length) {
    const input = tabsState[id].formKeysData.input_keys.find(el => el.type !== 'file')
    return JSON.stringify(input)
  }
  return '{"input": "message"}'
  // Object.keys(tabsState[id].formKeysData.input_keys).length > 0
  // ? JSON.stringify(tabsState[id].formKeysData.input_keys)
  // : '{"input": "message"}';
}

export function buildTweaks(flow) {
  if (!flow.data) return {}
  return flow.data.nodes.reduce((acc, node) => {
    acc[node.data.id] = {};
    return acc;
  }, {});
}

export function getRandomKeyByssmm(): string {
  const now = new Date();
  const seconds = String(now.getSeconds()).padStart(2, "0");
  const milliseconds = String(now.getMilliseconds()).padStart(3, "0");
  return seconds + milliseconds + Math.abs(Math.floor(Math.random() * 10001));
}

export const INVALID_CHARACTERS = [
  " ",
  ",",
  ".",
  ":",
  ";",
  "!",
  "?",
  "/",
  "\\",
  "(",
  ")",
  "[",
  "]",
  "\n",
];

export const regexHighlight = /\{([^}]+)\}/g;

export const varHighlightHTML = ({ name }: IVarHighlightType) => {
  const html = `<span class="font-semibold chat-message-highlight">{${name}}</span>`;
  return html;
};


export const generateUUID = (length: number) => {
  let d = new Date().getTime()
  const uuid = ''.padStart(length, 'x').replace(/[xy]/g, (c) => {
    const r = (d + Math.random() * 16) % 16 | 0
    d = Math.floor(d / 16)
    return (c == 'x' ? r : (r & 0x7 | 0x8)).toString(16)
  })
  return uuid
}

const copyTextInDom = (dom) => {
  const range = document.createRange();

  range.selectNode(dom);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);

  return new Promise((res) => {
    document.execCommand('copy');
    window.getSelection().removeAllRanges();
    res(dom.innerText);
  })
}

// 复制到剪切板
export const copyText = (text: string | HTMLElement) => {
  // 复制 dom 内文本
  if (typeof text !== 'string') return copyTextInDom(text)
  // 高级 API直接复制文本（需要 https 环境）
  if (navigator.clipboard && navigator.clipboard.writeText) {
    return navigator.clipboard.writeText(text)
  }
  // 通过把文本写入 dom, 间接通过选中 dom 复制文本
  const areaDom = document.createElement("textarea");
  // 设置样式使其不在屏幕上显示
  areaDom.style.position = 'absolute';
  areaDom.style.left = '-9999px';
  areaDom.value = text;
  document.body.appendChild(areaDom);

  // Selecting the textarea as a node makes Chrome serialize it with a newline
  // on each side, so a copied API key pastes as "\n<key>\n". Write the exact
  // string in the copy event instead of relying on the selection's text.
  const handleCopy = (e: ClipboardEvent) => {
    e.clipboardData?.setData('text/plain', text);
    e.preventDefault();
  };
  document.addEventListener('copy', handleCopy);
  return copyTextInDom(areaDom).then(() => {
    document.removeEventListener('copy', handleCopy);
    document.body.removeChild(areaDom);
  })
};
