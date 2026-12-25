import { atom } from 'recoil';
import type { TUser } from '~/types/chat';

const user = atom<TUser | undefined>({
  key: 'user',
  default: undefined,
});

export default {
  user,
};
