import type { HTMLAttributes, ReactNode, Ref } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";

export const MOTION_DURATION_FAST = 0.12;
export const MOTION_DURATION_NORMAL = 0.15;
export const MOTION_EASE_OUT = [0.23, 1, 0.32, 1] as const;

export function MotionRoot({ children }: { children: ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}

export function QuietReveal({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: MOTION_DURATION_NORMAL, ease: MOTION_EASE_OUT }}
      className={className}
    >
      {children}
    </motion.div>
  );
}

export function CrossFade({
  activeKey,
  children,
  className,
}: {
  activeKey: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <AnimatePresence mode="wait" initial={false}>
      <motion.div
        key={activeKey}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: MOTION_DURATION_FAST, ease: MOTION_EASE_OUT }}
        className={className}
      >
        {children}
      </motion.div>
    </AnimatePresence>
  );
}

export interface SlideOverPanelProps {
  open: boolean;
  onBackdropClick?: () => void;
  backdropClassName?: string;
  backdropTestId?: string;
  panelClassName?: string;
  panelRef?: Ref<HTMLDivElement>;
  panelProps?: Omit<HTMLAttributes<HTMLDivElement>, "className">;
  children: ReactNode;
}

export function SlideOverPanel({
  open,
  onBackdropClick,
  backdropClassName,
  backdropTestId,
  panelClassName,
  panelRef,
  panelProps,
  children,
}: SlideOverPanelProps) {
  return (
    <AnimatePresence>
      {open ? (
        <div className="fixed inset-0 z-50 flex justify-end">
          <motion.div
            aria-hidden="true"
            data-testid={backdropTestId}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: MOTION_DURATION_NORMAL, ease: MOTION_EASE_OUT }}
            onClick={onBackdropClick}
            className={backdropClassName}
          />
          <motion.div
            ref={panelRef}
            initial={{ opacity: 0, x: 16 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 16 }}
            transition={{ duration: MOTION_DURATION_NORMAL, ease: MOTION_EASE_OUT }}
            className={panelClassName}
            {...(panelProps as Record<string, unknown>)}
          >
            {children}
          </motion.div>
        </div>
      ) : null}
    </AnimatePresence>
  );
}
