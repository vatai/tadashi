#include <stdio.h>

#define N 50

double a[N], x[N], L[N][N], b[N], c[N][N];

void single_iteration(int n) {
#pragma scop
  for (int i = 0; i < 1; i++)
    for (int j = 1; j < n; j++)
      a[j] = a[j - 1] + i;
#pragma endscop
}

void triangular_solve(int n) {
#pragma scop
  for (int i = 0; i < n; i++) {
    for (int j = 0; j < i; j++)
      x[i] -= L[i][j] * x[j];
    x[i] = x[i] / L[i][i];
  }
#pragma endscop
}

void single_iteration_above(int n) {
#pragma scop
  for (int i = 0; i < 1; i++)
    for (int j = 0; j < n; j++)
      b[j] = i + j;
#pragma endscop
}

void single_iteration_between(int n) {
#pragma scop
  for (int i = 0; i < n; i++)
    for (int j = 0; j < 1; j++)
      for (int k = 0; k < n; k++)
        c[i][k] = i + j + k;
#pragma endscop
}

int main() {
  for (int i = 0; i < N; i++) {
    a[i] = x[i] = i + 1;
    for (int j = 0; j < N; j++)
      L[i][j] = (i == j) ? 2 : 1.0 / (i + j + 1);
  }
  single_iteration(N);
  triangular_solve(N);
  single_iteration_above(N);
  single_iteration_between(N);
  for (int i = 0; i < N; i++)
    printf("%f %f %f %f\n", a[i], x[i], b[i], c[i][N - 1 - i]);
  return 0;
}
