// ---------------------------------------------------------------------------
// SpatialCameraChoreographer — smooth cinematic camera transitions driven
// by the Creator Workflow step.
//
// Interpolates position, look-at target, and FOV using an exponential ease
// that reaches ~95 % of the target in ~1.35 s (configurable).
// Must be placed inside a parent <Canvas> with a PerspectiveCamera.
// ---------------------------------------------------------------------------

import { useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import * as THREE from 'three';
import type { WorkflowStep } from '../../core/use-creator-workflow';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface CameraKeyframe {
  position: THREE.Vector3Tuple;
  target: THREE.Vector3Tuple;
  fov: number;
}

export interface SpatialCameraChoreographerProps {
  step: WorkflowStep;
  /** Transition time-constant in seconds (default 1.35). */
  duration?: number;
}

// ---------------------------------------------------------------------------
// Keyframes
// ---------------------------------------------------------------------------

const KEYFRAMES: Record<WorkflowStep, CameraKeyframe> = {
  DASHBOARD: {
    position: [4, 3.2, 5],
    target: [0, 0, 0],
    fov: 50,
  },
  WIZARD_INTAKE: {
    position: [1.8, 1.0, 2.2],
    target: [0, 0.3, 0],
    fov: 42,
  },
  LIVE_GENERATION_VIEW: {
    position: [0, 0.8, 2.5],
    target: [0, 0.6, 0],
    fov: 38,
  },
  PREVIEW_EXPORT_VIEW: {
    position: [0, 1.2, 3.5],
    target: [0, 0.5, 0],
    fov: 28,
  },
};

// Pre-allocated vectors for the hot loop (zero GC per frame).
const _targetPos = new THREE.Vector3();
const _targetLook = new THREE.Vector3();

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function SpatialCameraChoreographer({
  step,
  duration = 1.35,
}: SpatialCameraChoreographerProps) {
  const { camera: rawCamera } = useThree();
  const camera = rawCamera as THREE.PerspectiveCamera;

  // Animated state — mutated in useFrame, never triggers a re-render.
  const pos = useRef(new THREE.Vector3());
  const look = useRef(new THREE.Vector3());
  const fov = useRef(camera.fov);
  const initialized = useRef(false);

  // One-time snap on first mount.
  if (!initialized.current) {
    const kf = KEYFRAMES[step];
    pos.current.set(...kf.position);
    look.current.set(...kf.target);
    fov.current = kf.fov;
    camera.position.copy(pos.current);
    camera.lookAt(look.current);
    camera.fov = fov.current;
    camera.updateProjectionMatrix();
    initialized.current = true;
  }

  // --------------------------------------------------
  // Animation loop
  // --------------------------------------------------

  useFrame((_state, delta) => {
    const kf = KEYFRAMES[step];

    // Exponential ease — framerate-independent, reaches ~95 % of the
    // target value in `duration` seconds of continuous updates.
    const lambda = 1 - Math.exp(-delta * (3 / duration));

    // Glide position.
    _targetPos.set(...kf.position);
    pos.current.lerp(_targetPos, lambda);

    // Glide look-at target.
    _targetLook.set(...kf.target);
    look.current.lerp(_targetLook, lambda);

    // Glide FOV.
    fov.current += (kf.fov - fov.current) * lambda;

    // Apply.
    camera.position.copy(pos.current);
    camera.lookAt(look.current);

    if (Math.abs(camera.fov - fov.current) > 0.01) {
      camera.fov = fov.current;
      camera.updateProjectionMatrix();
    }
  });

  return null;
}
