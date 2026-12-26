import { useRecoilValue } from 'recoil';
import { atomWithLocalStorage } from '~/store/utils';

const localStorageAtoms = {
  fontSize: atomWithLocalStorage('fontSize', 'text-base'),
  chatDirection: atomWithLocalStorage('chatDirection', 'LTR'),
  showThinking: atomWithLocalStorage('showThinking', true),
  LaTeXParsing: atomWithLocalStorage('LaTeXParsing', true),
};

export default localStorageAtoms;

/** Read-only access to the LaTeX preference for components that may not import Recoil. */
export const useLaTeXParsing = () => useRecoilValue(localStorageAtoms.LaTeXParsing);
