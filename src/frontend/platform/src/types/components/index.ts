import { ReactNode } from "react";
import { APIClassType } from "../api";
import { TypeModal } from "@/utils";

export type TextAreaComponentType = {
  field_name?: string;
  nodeClass?: APIClassType;
  setNodeClass?: (value: APIClassType) => void;
  disabled: boolean;
  onChange: (value: string[] | string) => void;
  value: string;
  editNode?: boolean;
  id?: string;
  readonly?: boolean;
  type?: TypeModal;
};

export type FileComponentType = {
  disabled: boolean;
  onChange: (value: string[] | string) => void;
  value: string;
  fileTypes?: Array<string>;
  onFileChange: (value: string | string[]) => void;
  editNode?: boolean;
  /** Suffix array, or an `.a,.b` accept string as built by fileAcceptToInputAccept. */
  suffixes?: string[] | string;
  placeholder?: string;
  isSSO?: boolean;
  multiple?: boolean;
};

export interface IVarHighlightType {
  name: string;
}

export type modalHeaderType = {
  children: ReactNode;
  description: string | null;
};
