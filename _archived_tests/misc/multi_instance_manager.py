#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TokenPool CREATE Multi-Instance Manager - 500/s"""
import os
import sys
import time
import subprocess
import signal
import json
from pathlib import Path

BASE_DIR = Path(r"C:\Users\Administrator\Desktop\id检查")
CHECKER_SCRIPT = BASE_DIR / "check_appleid_create.py"

# Configuration
CONFIG = {
    'num_instances': 7,
    'threads_per_instance': 800,
    'proxy': 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'base_port': 5001,
}

class InstanceManager:
    def __init__(self):
        self.instances = []
        self.pids = []

    def start_instance(self, instance_id, input_file, output_dir):
        """Start a single checker instance"""
        output_file = output_dir / f"instance_{instance_id}_result.txt"
        log_file = output_dir / f"instance_{instance_id}.log"

        cmd = [
            sys.executable,
            str(CHECKER_SCRIPT),
            str(input_file),
            '--threads', str(CONFIG['threads_per_instance']),
            '--proxy', CONFIG['proxy'],
            '-o', str(output_file),
        ]

        print(f"[Instance{instance_id}] Starting: PID will be assigned")

        with open(log_file, 'w', encoding='utf-8') as log:
            proc = subprocess.Popen(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=str(BASE_DIR)
            )

        self.instances.append({
            'id': instance_id,
            'proc': proc,
            'pid': proc.pid,
            'input': input_file,
            'output': output_file,
            'log': log_file,
            'start_time': time.time()
        })
        self.pids.append(proc.pid)

        return proc.pid

    def start_all(self, email_file, output_dir):
        """Start all instances"""
        output_dir = Path(output_dir)
        output_dir.mkdir(exist_ok=True)

        print(f"Starting {CONFIG['num_instances']} checker instances...")
        print(f"Total concurrency: {CONFIG['num_instances'] * CONFIG['threads_per_instance']}")
        print(f"Expected throughput: {CONFIG['num_instances'] * 80}/s")
        print()

        for i in range(1, CONFIG['num_instances'] + 1):
            pid = self.start_instance(i, email_file, output_dir)
            print(f"[Instance{i}] Started (PID: {pid})")
            time.sleep(1)

        print()
        print("All instances started")
        print(f"PIDs: {self.pids}")

    def monitor(self):
        """Monitor all instances"""
        print()
        print("Monitoring... (Ctrl+C to stop)")
        print()

        try:
            while True:
                time.sleep(10)

                running = 0
                for inst in self.instances:
                    if inst['proc'].poll() is None:
                        running += 1
                    else:
                        returncode = inst['proc'].returncode
                        print(f"[Instance{inst['id']}] Finished (exit code: {returncode})")

                if running == 0:
                    print("All instances completed")
                    break

                print(f"Running: {running}/{len(self.instances)} instances")

        except KeyboardInterrupt:
            print("\nReceived interrupt signal, stopping all instances...")
            self.stop_all()

    def stop_all(self):
        """Stop all instances"""
        for inst in self.instances:
            if inst['proc'].poll() is None:
                print(f"[Instance{inst['id']}] Sending terminate signal...")
                try:
                    inst['proc'].terminate()
                    inst['proc'].wait(timeout=5)
                except:
                    print(f"[Instance{inst['id']}] Force kill...")
                    inst['proc'].kill()

        print("All instances stopped")

    def aggregate_results(self, output_dir):
        """Aggregate results from all instances"""
        output_dir = Path(output_dir)
        all_results = []

        for inst in self.instances:
            result_file = inst['output']
            if result_file.exists():
                with open(result_file, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
                    all_results.extend(lines)

        unique_results = list(set(all_results))

        final_output = output_dir / "aggregated_results.txt"
        with open(final_output, 'w', encoding='utf-8') as f:
            f.writelines(unique_results)

        print(f"\nAggregated results: {final_output}")
        print(f"Total: {len(unique_results)} registered emails")

        return final_output

def main():
    import argparse

    parser = argparse.ArgumentParser(description='TokenPool CREATE Multi-Instance Manager')
    parser.add_argument('email_file', help='Email list file')
    parser.add_argument('--instances', type=int, default=7, help='Number of instances (default 7)')
    parser.add_argument('--threads', type=int, default=800, help='Threads per instance (default 800)')
    parser.add_argument('--output-dir', default='./multi_instance_output', help='Output directory')

    args = parser.parse_args()

    CONFIG['num_instances'] = args.instances
    CONFIG['threads_per_instance'] = args.threads

    manager = InstanceManager()

    manager.start_all(args.email_file, args.output_dir)

    manager.monitor()

    manager.aggregate_results(args.output_dir)

if __name__ == '__main__':
    main()
