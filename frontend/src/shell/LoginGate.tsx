import { useLayoutEffect, useRef } from "react";
import { mountLogin } from "./loginForm";

export interface LoginGateProps {
  initialError?: string;
  onAuthenticated: () => Promise<void>;
}

export function LoginGate({ initialError = "", onAuthenticated }: LoginGateProps) {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => mountLogin(host.current!, onAuthenticated, initialError), [onAuthenticated, initialError]);
  return <div ref={host} />;
}
