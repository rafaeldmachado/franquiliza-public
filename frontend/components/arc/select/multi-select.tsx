"use client";

import type { CSSProperties } from "react";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { Check, ChevronDown } from "lucide-react";
import styles from "./select.module.css";

type Choice = { value: string; label: string; disabled?: boolean };

export function MultiSelect({
  label, value, groups, onToggle, disabled, className, contentClassName, contentStyle,
}: {
  label: string;
  value: string[];
  groups: { label?: string; options: Choice[] }[];
  onToggle: (value: string, checked: boolean) => void;
  disabled?: boolean;
  className?: string;
  contentClassName?: string;
  contentStyle?: CSSProperties;
}) {
  const shown = value.length ? `${label} (${value.length})` : label;
  return (
    <div className={styles.field}>
      <Dropdown.Root modal={false}>
        <Dropdown.Trigger disabled={disabled} className={[styles.trigger, className].filter(Boolean).join(" ")}>
          <span className={styles.valueText}><span data-placeholder={value.length ? undefined : ""}>{shown}</span></span>
          <ChevronDown className={styles.chevron} size={16} strokeWidth={1.75} aria-hidden="true" />
        </Dropdown.Trigger>
        <Dropdown.Portal>
          <Dropdown.Content
            align="start" sideOffset={4} collisionPadding={12} style={contentStyle}
            className={[styles.content, styles.multiContent, contentClassName].filter(Boolean).join(" ")}
          >
            {groups.map((group, index) => (
              <Dropdown.Group key={index} aria-label={group.label}>
                {group.label && <Dropdown.Label className={styles.groupLabel}>{group.label}</Dropdown.Label>}
                {group.options.map((option) => (
                  <Dropdown.CheckboxItem
                    key={option.value}
                    className={group.label ? `${styles.item} ${styles.groupedItem}` : styles.item}
                    checked={value.includes(option.value)}
                    disabled={option.disabled}
                    onCheckedChange={(checked) => onToggle(option.value, checked)}
                    onSelect={(event) => event.preventDefault()}
                  >
                    {option.label}
                    <Dropdown.ItemIndicator className={styles.indicator}>
                      <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                    </Dropdown.ItemIndicator>
                  </Dropdown.CheckboxItem>
                ))}
              </Dropdown.Group>
            ))}
          </Dropdown.Content>
        </Dropdown.Portal>
      </Dropdown.Root>
    </div>
  );
}
