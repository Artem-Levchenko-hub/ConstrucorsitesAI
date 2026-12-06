import type { ComponentPropsWithoutRef } from "react";
import { cn } from "@/lib/utils";
import styles from "./max-phone-frame.module.css";

export function MaxPhoneFrame({ className, children, ...props }: ComponentPropsWithoutRef<"div">) {
  return <div {...props} className={cn(styles.frame, className)}>
    <span className={styles.upperVolume} aria-hidden="true" />
    <span className={styles.lowerVolume} aria-hidden="true" />
    <span className={styles.power} aria-hidden="true" />
    {children}
  </div>;
}
