#include <stdio.h>

#define N 6

/* A dependent nest: only `j` carries a dependence. */
void dependent(int n, double A[n][n]) {
#pragma scop
  for (int j = 1; j < n; j++)
    for (int i = 1; i < n; i++)
      A[i][j] = A[i][j - 1] + A[i][j];
#pragma endscop
}

/* A loop without parameters. */
void constant(double B[N]) {
#pragma scop
  for (int i = 1; i < 6; i++)
    B[i] = B[i - 1] + i;
#pragma endscop
}

/* A sequence nested in a sequence. */
void nested(int n, double A[n][n], double B[n]) {
#pragma scop
  for (int i = 0; i < n; i++) {
    B[i] = 0;
    for (int j = 0; j < n; j++) {
      A[i][j] = A[i][j] * 2;
      B[i] = B[i] + A[i][j];
    }
    B[i] = B[i] / 2;
  }
#pragma endscop
}

int main() {
  double A[N][N], B[N];
  for (int i = 0; i < N; i++) {
    B[i] = i;
    for (int j = 0; j < N; j++)
      A[i][j] = i * N + j;
  }
  dependent(N, A);
  constant(B);
  for (int i = 0; i < N; i++)
    printf("%g ", B[i]);
  nested(N, A, B);
  for (int i = 0; i < N; i++) {
    printf("\n%g:", B[i]);
    for (int j = 0; j < N; j++)
      printf(" %g", A[i][j]);
  }
  printf("\n");
  return 0;
}
