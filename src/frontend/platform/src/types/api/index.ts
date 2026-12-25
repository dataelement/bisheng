import { FlowType } from "../flow";
export type APIKindType = { [key: string]: APIClassType };
export type APITemplateType = {
  [key: string]: TemplateVariableType;
};

export type CustomFieldsType = {
  [key: string]: Array<string>;
};

export type APIClassType = {
  base_classes: Array<string>;
  description: string;
  template: APITemplateType;
  display_name: string;
  icon?: string;
  input_types?: Array<string>;
  output_types?: Array<string>;
  custom_fields?: CustomFieldsType;
  beta?: boolean;
  documentation: string;
  error?: string;
  official?: boolean;
  flow?: FlowType;
  [key: string]:
    | Array<string>
    | string
    | APITemplateType
    | boolean
    | FlowType
    | CustomFieldsType
    | boolean
    | undefined;
};

export type TemplateVariableType = {
  type: string;
  required: boolean;
  placeholder?: string;
  list: boolean;
  show: boolean;
  readonly?: boolean;
  multiline?: boolean;
  value?: any;
  dynamic?: boolean;
  proxy?: { id: string; field: string };
  input_types?: Array<string>;
  display_name?: string;
  name?: string;
  [key: string]: any;
};
