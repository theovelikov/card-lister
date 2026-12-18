import { useMediaQuery } from "@/hooks/useMediaQuery";
import ReactSelect, {
  type ClassNamesConfig,
  type GroupBase,
  type MultiValue,
  type Props as ReactSelectProps,
  type SingleValue,
} from "react-select";

export interface SelectOption {
  readonly label: string;
  readonly value: string;
}

export type SelectOptionOrGroup = SelectOption | GroupBase<SelectOption>;

type BaseProps = {
  options: readonly SelectOptionOrGroup[];
  placeholder?: string;
  isSearchable?: boolean;
  isClearable?: boolean;
  isDisabled?: boolean;
  className?: string;
  menuPlacement?: "auto" | "top" | "bottom";
  compact?: boolean;
};

type SingleSelectProps = BaseProps & {
  isMulti?: false;
  value: string | null;
  onChange: (value: string | null) => void;
};

type MultiSelectProps = BaseProps & {
  isMulti: true;
  value: string[];
  onChange: (values: string[]) => void;
};

export type SelectProps = SingleSelectProps | MultiSelectProps;

const cn = (...classes: (string | false | undefined)[]) => classes.filter(Boolean).join(" ");

export default function Select(props: SelectProps) {
  const {
    options,
    placeholder,
    isSearchable = true,
    isClearable = false,
    isDisabled = false,
    className,
    menuPlacement = "auto",
    compact = false,
  } = props;

  const flatOptions: SelectOption[] = options.flatMap((o) => ("options" in o ? o.options : [o]));

  const selectedOptions = props.isMulti
    ? flatOptions.filter((o) => props.value.includes(o.value))
    : (flatOptions.find((o) => o.value === props.value) ?? null);

  const handleChange = (newValue: MultiValue<SelectOption> | SingleValue<SelectOption>) => {
    if (props.isMulti) {
      props.onChange((newValue as MultiValue<SelectOption>).map((o) => o.value));
    } else {
      const single = newValue as SingleValue<SelectOption>;
      props.onChange(single ? single.value : null);
    }
    // Return focus to body so global keyboard shortcuts (e.g. arrow nav) work
    if (document.activeElement instanceof HTMLElement) {
      document.activeElement.blur();
    }
  };

  // A 30px control is an unusable touch target, and iOS zooms the viewport
  // when a focused input is under 16px. Both only matter below md.
  const isMobile = !useMediaQuery("(min-width: 768px)");
  const height = isMobile ? "44px" : compact ? "30px" : "38px";
  const fieldFontSize = isMobile ? "16px" : "0.875rem";

  const classNames: ClassNamesConfig<SelectOption, boolean, GroupBase<SelectOption>> = {
    container: () => cn(className),
    control: ({ isFocused }) =>
      cn(
        "!rounded-md !border !transition-all !cursor-pointer",
        isFocused ? "!border-accent !ring-2 !ring-accent/15 !shadow-none" : "!border-border hover:!border-border-input",
        isDisabled ? "!opacity-60 !cursor-not-allowed" : "",
        "!bg-transparent"
      ),
    valueContainer: () => cn(compact ? "!px-1.5 !py-0" : "!px-3 !py-0.5"),
    input: () => "!text-content-primary !m-0 !p-0",
    singleValue: () => "!text-content-primary",
    multiValue: () => "!rounded !bg-elevated !border !border-border",
    multiValueLabel: () => "!text-content-primary !text-xs !px-1.5 !py-0.5",
    multiValueRemove: () => "!text-content-tertiary hover:!bg-elevated hover:!text-content-primary !rounded-r",
    placeholder: () => "!text-content-faint",
    indicatorSeparator: () => "!bg-border",
    dropdownIndicator: ({ isFocused }) =>
      cn(
        "!transition-colors",
        compact ? "!p-0.5" : "!p-1.5",
        isFocused ? "!text-content-secondary" : "!text-content-muted"
      ),
    clearIndicator: () => "!p-1.5 !text-content-muted hover:!text-content-secondary",
    menu: () => "!rounded-lg !border !border-border !bg-surface !shadow-dropdown !mt-1 !z-50 !overflow-hidden",
    menuList: () => "!py-1 !max-h-60",
    option: ({ isSelected, isFocused }) =>
      cn(
        "!px-3 !text-sm !cursor-pointer !transition-colors !rounded-sm !mx-1",
        compact ? "!py-1.5" : "!py-2",
        isSelected
          ? "!bg-accent !text-white"
          : isFocused
            ? "!bg-elevated !text-content-primary"
            : "!text-content-secondary"
      ),
    noOptionsMessage: () => "!text-content-muted !text-sm !py-3",
    groupHeading: () => "!text-[11px] !font-medium !text-content-muted !px-3 !py-2",
  };

  const selectProps: ReactSelectProps<SelectOption, boolean, GroupBase<SelectOption>> = {
    options,
    value: selectedOptions,
    onChange: handleChange,
    isMulti: props.isMulti ?? false,
    placeholder: placeholder ?? "Select...",
    isSearchable,
    isClearable,
    isDisabled,
    menuPlacement,
    classNames,
    unstyled: false,
    styles: {
      control: (base) => ({ ...base, minHeight: height }),
      valueContainer: (base) => ({ ...base, minHeight: height }),
      indicatorsContainer: (base) => ({ ...base, minHeight: height }),
      menuPortal: (base) => ({ ...base, zIndex: 9999 }),
      input: (base) => ({
        ...base,
        fontSize: fieldFontSize,
        lineHeight: "1.25rem",
      }),
      singleValue: (base) => ({
        ...base,
        fontSize: fieldFontSize,
        lineHeight: "1.25rem",
      }),
      placeholder: (base) => ({
        ...base,
        fontSize: fieldFontSize,
        lineHeight: "1.25rem",
      }),
    },
    menuPortalTarget: document.body,
  };

  return <ReactSelect {...selectProps} />;
}
