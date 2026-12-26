import { useRecoilValue } from 'recoil';
import store from '~/store';

/** The user's setting for showing an answer's reasoning. */
export const useShowThinking = () => useRecoilValue<boolean>(store.showThinking);
