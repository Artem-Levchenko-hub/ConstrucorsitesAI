import type { ComponentPropsWithoutRef } from "react";
import { cn } from "@/lib/utils";
import styles from "./max-phone-frame.module.css";

export function MaxPhoneFrame({ className, children, device, ...props }: ComponentPropsWithoutRef<"div"> & {
  device?: "iphone-15-pro";
}) {
  return <div {...props} className={cn(styles.frame, device && styles.titaniumFrame, className)}>
    {device && <span className={styles.action} aria-hidden="true" />}
    <span className={styles.upperVolume} aria-hidden="true" />
    <span className={styles.lowerVolume} aria-hidden="true" />
    <span className={styles.power} aria-hidden="true" />
    {children}
  </div>;
}
