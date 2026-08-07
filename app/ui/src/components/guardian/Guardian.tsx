import { Suspense, useRef } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import { Environment, OrbitControls, useGLTF, Html, Center } from '@react-three/drei';
import { usePipelineStore } from '../../core/store';

function CompanionModel({ url }: { url: string }) {
  const gltf = useGLTF(url) as any;
  const ref = useRef<any>();

  // subtle idle animation
  useFrame((state, delta) => {
    if (ref.current) {
      ref.current.rotation.y += delta * 0.15;
    }
  });

  return (
    <group ref={ref}>
      <primitive object={gltf.scene} dispose={null} />
    </group>
  );
}

export default function Guardian() {
  const phase = usePipelineStore((s) => s.phase);
  const guardianMessage = usePipelineStore((s) => s.guardianMessage);
  // load GLB via Vite asset import so dev server serves it correctly
  // Load companion GLB from mock pipeline server which will serve the file
  const glbUrl = 'http://localhost:8769/models/companion.glb';

  return (
    <div className="pointer-events-none fixed inset-0 z-10 flex items-center justify-center bg-black">
      <div className="relative w-full h-full overflow-hidden">
        <div className="absolute inset-0 bg-black/20" />
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_top,rgba(255,255,255,0.06),transparent_35%)] opacity-50 pointer-events-none" />
        <div className="absolute inset-x-0 bottom-0 h-1/3 bg-[radial-gradient(circle_at_center,rgba(255,255,255,0.04),transparent_45%)] pointer-events-none" />

        <div style={{ position: 'relative', width: '100%', height: '100%' }}>
          <Canvas camera={{ position: [0, 1.4, 4], fov: 45 }} style={{ width: '100%', height: '100%' }}>
            <ambientLight intensity={0.6} />
            <directionalLight position={[5, 10, 7]} intensity={1.2} />
            <Suspense fallback={<Html center>Loading companion...</Html>}>
              <Center top>
                <CompanionModel url={glbUrl} />
              </Center>
              <Environment preset="studio" background={false} />
            </Suspense>
            <OrbitControls enablePan={false} enableZoom={false} enableRotate={false} />
          </Canvas>
          <div style={{ position: 'absolute', left: 24, bottom: 36, pointerEvents: 'none' }}>
            <div className="glass rounded-xl p-3 text-sm text-white/90">{guardianMessage}</div>
          </div>
        </div>
      </div>
    </div>
  );
}
