import { useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';

const SKIN_COLOR = '#f0d7b5';
const HAIR_COLOR = '#131313';
const SHIRT_COLOR = '#101010';
const JACKET_COLOR = '#111111';
const TRIM_COLOR = '#f9fafb';
const BELT_COLOR = '#d6b68a';
const PANTS_COLOR = '#d9c5a6';
const SHOE_COLOR = '#f3f3f3';
const BASE_COLOR = '#080808';

export default function GuardianModel() {
  const groupRef = useRef<THREE.Group>(null);
  const leftArmRef = useRef<THREE.Group>(null);
  const rightArmRef = useRef<THREE.Group>(null);
  const headRef = useRef<THREE.Group>(null);

  const guardianMood = usePipelineStore((s) => s.guardianMood);
  const phase = usePipelineStore((s) => s.phase);

  useFrame((state, delta) => {
    const group = groupRef.current;
    const leftArm = leftArmRef.current;
    const rightArm = rightArmRef.current;
    const head = headRef.current;
    if (!group || !leftArm || !rightArm || !head) return;

    const t = state.clock.elapsedTime;
    const isSpeaking = guardianMood === 'speaking';
    const isTriumph = guardianMood === 'triumph' || phase === 'completed';
    const sway = Math.sin(t * 0.8) * 0.04;
    const lift = isSpeaking ? 0.18 : 0.08;

    group.rotation.y = sway;
    group.position.y = Math.sin(t * 0.6) * 0.02;

    leftArm.rotation.x = -0.4 + Math.sin(t * 1.4) * 0.08;
    rightArm.rotation.x = -0.2 + Math.sin(t * 1.6 + 1.2) * 0.07;

    if (isSpeaking) {
      leftArm.rotation.z = 0.1;
      rightArm.rotation.z = -0.08;
    } else {
      leftArm.rotation.z = 0.06;
      rightArm.rotation.z = -0.04;
    }

    head.rotation.y = Math.sin(t * 0.3) * 0.06;
    head.position.y = 1.73 + (isTriumph ? Math.sin(t * 3) * 0.01 : 0);

    if (isTriumph) {
      group.position.y += 0.1 * Math.abs(Math.sin(t * 2));
    }
  });

  return (
    <group ref={groupRef} position={[0, -1.2, 0]} scale={[0.85, 0.85, 0.85]}>
      <group ref={headRef} position={[0, 2.25, 0]}>
        <mesh position={[0, 0, 0]}>
          <sphereGeometry args={[0.24, 64, 64]} />
          <meshStandardMaterial color={SKIN_COLOR} metalness={0.08} roughness={0.55} />
        </mesh>
        <mesh position={[0, 0.12, -0.02]}>
          <sphereGeometry args={[0.22, 64, 64]} />
          <meshStandardMaterial color={HAIR_COLOR} metalness={0.15} roughness={0.2} />
        </mesh>
        <mesh position={[-0.06, 0.0, 0.18]}>
          <sphereGeometry args={[0.04, 32, 32]} />
          <meshStandardMaterial color="#ffffff" metalness={0.15} roughness={0.2} />
        </mesh>
        <mesh position={[0.06, 0.0, 0.18]}>
          <sphereGeometry args={[0.04, 32, 32]} />
          <meshStandardMaterial color="#ffffff" metalness={0.15} roughness={0.2} />
        </mesh>
        <mesh position={[-0.06, 0.0, 0.19]}>
          <sphereGeometry args={[0.015, 16, 16]} />
          <meshStandardMaterial color="#0f172a" metalness={0.1} roughness={0.3} />
        </mesh>
        <mesh position={[0.06, 0.0, 0.19]}>
          <sphereGeometry args={[0.015, 16, 16]} />
          <meshStandardMaterial color="#0f172a" metalness={0.1} roughness={0.3} />
        </mesh>
        <mesh position={[0, -0.06, 0.215]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.01, 0.012, 0.02, 12]} />
          <meshStandardMaterial color="#6b7280" metalness={0.1} roughness={0.4} />
        </mesh>
        <mesh position={[0, -0.14, 0.20]} rotation={[Math.PI / 2, 0, 0]}>
          <cylinderGeometry args={[0.03, 0.03, 0.006, 12]} />
          <meshStandardMaterial color="#111827" metalness={0.08} roughness={0.4} />
        </mesh>
      </group>

      <mesh position={[0, 1.95, 0]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.08, 0.08, 0.2, 20]} />
        <meshStandardMaterial color={SKIN_COLOR} metalness={0.08} roughness={0.55} />
      </mesh>

      <group position={[0, 0.9, 0]}> 
        <mesh position={[0, 0.18, 0]}>
          <boxGeometry args={[0.5, 0.7, 0.28]} />
          <meshStandardMaterial color={JACKET_COLOR} metalness={0.22} roughness={0.45} />
        </mesh>
        <mesh position={[0, 0.05, 0.148]}>
          <boxGeometry args={[0.28, 0.38, 0.02]} />
          <meshStandardMaterial color={SHIRT_COLOR} metalness={0.15} roughness={0.35} />
        </mesh>
        <mesh position={[0.08, 0.5, 0.148]} rotation={[0.1, 0, 0]}>
          <boxGeometry args={[0.12, 0.2, 0.02]} />
          <meshStandardMaterial color={TRIM_COLOR} metalness={0.35} roughness={0.25} />
        </mesh>
        <mesh position={[-0.08, 0.5, 0.148]} rotation={[-0.1, 0, 0]}>
          <boxGeometry args={[0.12, 0.2, 0.02]} />
          <meshStandardMaterial color={TRIM_COLOR} metalness={0.35} roughness={0.25} />
        </mesh>
        <mesh position={[0, 0.72, 0.11]} rotation={[0.35, 0, 0]}>
          <boxGeometry args={[0.2, 0.08, 0.08]} />
          <meshStandardMaterial color={TRIM_COLOR} metalness={0.35} roughness={0.25} />
        </mesh>
        <mesh position={[0, -0.02, 0]}>
          <boxGeometry args={[0.46, 0.06, 0.24]} />
          <meshStandardMaterial color={BELT_COLOR} metalness={0.15} roughness={0.5} />
        </mesh>
      </group>

      <group
        ref={leftArmRef}
        position={[-0.34, 1.04, 0]}
        rotation={[-0.28, 0, 0.18]}
      >
        <mesh position={[0, -0.3, 0]}>
          <cylinderGeometry args={[0.08, 0.08, 0.5, 20]} />
          <meshStandardMaterial color={JACKET_COLOR} metalness={0.2} roughness={0.45} />
        </mesh>
        <mesh position={[0, -0.58, 0]}>
          <sphereGeometry args={[0.085, 20, 20]} />
          <meshStandardMaterial color={SKIN_COLOR} metalness={0.08} roughness={0.55} />
        </mesh>
      </group>

      <group
        ref={rightArmRef}
        position={[0.34, 1.1, 0]}
        rotation={[-0.35, 0, -0.1]}
      >
        <mesh position={[0, -0.22, 0]}>
          <cylinderGeometry args={[0.085, 0.085, 0.46, 20]} />
          <meshStandardMaterial color={JACKET_COLOR} metalness={0.2} roughness={0.45} />
        </mesh>
        <mesh position={[0, -0.55, 0]}>
          <sphereGeometry args={[0.085, 20, 20]} />
          <meshStandardMaterial color={SKIN_COLOR} metalness={0.08} roughness={0.55} />
        </mesh>
      </group>

      <group position={[-0.12, -0.1, 0]}>
        <mesh position={[0, -0.75, 0]}>
          <cylinderGeometry args={[0.11, 0.11, 1.1, 20]} />
          <meshStandardMaterial color={PANTS_COLOR} metalness={0.1} roughness={0.65} />
        </mesh>
      </group>
      <group position={[0.12, -0.1, 0]}>
        <mesh position={[0, -0.75, 0]}>
          <cylinderGeometry args={[0.11, 0.11, 1.1, 20]} />
          <meshStandardMaterial color={PANTS_COLOR} metalness={0.1} roughness={0.65} />
        </mesh>
      </group>

      <mesh position={[-0.12, -1.35, 0.08]} rotation={[-0.05, 0, 0]}>
        <boxGeometry args={[0.22, 0.08, 0.32]} />
        <meshStandardMaterial color={SHOE_COLOR} metalness={0.15} roughness={0.5} />
      </mesh>
      <mesh position={[0.12, -1.35, 0.08]} rotation={[-0.05, 0, 0]}>
        <boxGeometry args={[0.22, 0.08, 0.32]} />
        <meshStandardMaterial color={SHOE_COLOR} metalness={0.15} roughness={0.5} />
      </mesh>

      <mesh position={[0, -0.55, -0.1]} rotation={[-0.08, 0, 0]}>
        <cylinderGeometry args={[0.35, 0.35, 0.06, 16]} />
        <meshStandardMaterial color={BASE_COLOR} transparent opacity={0.55} />
      </mesh>
    </group>
  );
}
