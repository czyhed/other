/** Route entry props. Pass signal to requests and ignore their results after it aborts.
 *  For requests superseded within the same route, combine it with an operation-specific signal. */
export type FeaturePageProps = {
  csrf: string;
  isSuperadmin: boolean;
  canManageSkills: boolean;
  /** Report a 401 returned to this route from a protected endpoint. */
  expire: () => void;
  signal: AbortSignal;
  employeeId: string | undefined;
  hash: string;
};
